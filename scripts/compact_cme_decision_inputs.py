"""Compact 0041 CME decision inputs with a preview from the same target database.

Run from the repository root with python -m scripts.compact_cme_decision_inputs.
Set CME_COMPACTION_DSN explicitly to a libpq DSN with host, port and dbname.
Preview with --expect-database NAME. Apply with --apply --expect-fingerprint HEX
from that preview. After a completed apply, a fresh preview reports any remaining work.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass

import psycopg2
from psycopg2.extensions import parse_dsn

from database.queries.cme_results import _INPUT_FIELDS, _INPUT_OWNER_SCOPE, canonical_hash


REVISION = "20261213_0041"
DECISION = "cme_options_decision"
INPUT_COLUMNS = tuple(column.name for column in _INPUT_FIELDS)
IMMUTABLE = "cme_result_immutable"
RELATIONS = ("cme_result_version", "cme_result_input", "cme_result_exposure_input")
REQUIRED_TRIGGERS = {
    ("cme_result_version", IMMUTABLE): (27, "cme_result_write_once"),
    ("cme_result_input", IMMUTABLE): (27, "cme_result_write_once"),
    ("cme_result_version", "cme_result_transaction"): (7, "cme_result_set_transaction"),
    ("cme_result_input", "cme_result_frozen_children"): (7, "cme_result_same_transaction"),
    ("cme_result_version", "cme_decision_input_owner_guard"): (7, "cme_decision_input_owner_guard"),
    ("cme_result_input", "cme_decision_input_owner_guard"): (7, "cme_decision_input_owner_guard"),
}


class CompactionError(RuntimeError):
    pass


@dataclass
class Snapshot:
    catalog: dict
    versions: dict
    inputs: dict
    exposures: list


def _fetch(cursor, query, parameters=None):
    cursor.execute(query, parameters)
    return cursor.fetchall()


def _catalog(cursor):
    relations = _fetch(cursor, """
        SELECT oid, relname, relkind FROM pg_class
        WHERE relnamespace = 'public'::regnamespace AND relname IN %s ORDER BY relname
    """, (RELATIONS,))
    if len(relations) != len(RELATIONS) or any(kind != "r" for _, _, kind in relations):
        raise CompactionError("expected the 0041 CME tables in public schema")
    ids = [oid for oid, _, _ in relations]
    columns = _fetch(cursor, """
        SELECT attname FROM pg_attribute WHERE attrelid = 'cme_result_input'::regclass
        AND attnum > 0 AND NOT attisdropped
    """)
    if len(INPUT_COLUMNS) != 22 or {name for (name,) in columns} != {*INPUT_COLUMNS, "id", "result_id"}:
        raise CompactionError("unexpected CME input columns")
    triggers = _fetch(cursor, """
        SELECT t.oid, t.tgrelid::regclass::text, t.tgname, t.tgenabled, t.tgisinternal,
               t.tgtype, n.nspname, p.proname, pg_get_triggerdef(t.oid)
        FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE t.tgrelid = ANY(%s::oid[]) ORDER BY t.oid
    """, (ids,))
    found = set()
    for _, table, name, enabled, internal, events, schema, function, _ in triggers:
        key = (table, name)
        if key in REQUIRED_TRIGGERS:
            if (enabled, internal, schema) != ("O", False, "public") or (events, function) != REQUIRED_TRIGGERS[key]:
                raise CompactionError(f"unexpected trigger {table}.{name}")
            found.add(key)
        elif internal and enabled not in ("O", "A"):
            raise CompactionError(f"disabled constraint trigger {table}.{name}")
        elif not internal and table in RELATIONS[:2] and events & (8 | 16):
            raise CompactionError(f"unexpected mutation trigger {table}.{name}")
    if found != REQUIRED_TRIGGERS.keys():
        raise CompactionError("missing 0041 CME guards")
    if _fetch(cursor, "SELECT 1 FROM pg_rewrite WHERE ev_class = ANY(%s::oid[])", (ids,)):
        raise CompactionError("unexpected rewrite rule on CME tables")
    constraints = _fetch(cursor, """
        SELECT oid, conrelid::regclass::text, confrelid::regclass::text, conname,
               convalidated, pg_get_constraintdef(oid)
        FROM pg_constraint WHERE conrelid = ANY(%s::oid[]) OR confrelid = ANY(%s::oid[])
        ORDER BY oid
    """, (ids, ids))
    incoming_input = [(source, valid, definition) for _, source, target, _, valid, definition in constraints
                      if target == "cme_result_input"]
    if incoming_input != [(
        "cme_result_exposure_input", True,
        "FOREIGN KEY (result_id, input_id) REFERENCES cme_result_input(result_id, id) ON DELETE RESTRICT",
    )] or not any(
        source == target == "cme_result_version" and name == "fk_cme_result_input_owner" and valid
        and definition == "FOREIGN KEY (input_owner_result_id) REFERENCES cme_result_version(id) ON DELETE RESTRICT"
        for _, source, target, name, valid, definition in constraints
    ):
        raise CompactionError("unexpected CME input foreign keys")
    if not any(
        source == "cme_result_input" and name == "uq_cme_result_input_order" and valid
        and definition == "UNIQUE (result_id, role, ordinal)"
        for _, source, _, name, valid, definition in constraints
    ):
        raise CompactionError("missing unique CME input role and ordinal")
    indexes = _fetch(cursor, """
        SELECT indexrelid, indisvalid, pg_get_indexdef(indexrelid)
        FROM pg_index WHERE indrelid = ANY(%s::oid[]) ORDER BY indexrelid
    """, (ids,))
    return dict(relations=relations, triggers=triggers, constraints=constraints, indexes=indexes)


def _input_fields(alias):
    return ", ".join(f'{alias}."{column}"' for column in INPUT_COLUMNS)


def _snapshot(cursor):
    catalog = _catalog(cursor)
    cursor.execute("SELECT * FROM cme_result_version ORDER BY id")
    columns = [column.name for column in cursor.description]
    versions = {result["id"]: result for result in (dict(zip(columns, row)) for row in cursor.fetchall())}
    inputs = defaultdict(dict)
    # The binary row includes NULL markers. Group size bounds the aggregate to
    # two short digests per logical member, without loading 22 columns into Python.
    for result_id, role, count, physical, logical, bound in _fetch(cursor, f"""
        SELECT i.result_id, i.role, count(*),
            encode(sha256(string_agg(sha256(record_send(i)), ''::bytea ORDER BY i.ordinal)), 'hex'),
            encode(sha256(string_agg(sha256(record_send(ROW({_input_fields('i')}))),
                                      ''::bytea ORDER BY i.ordinal)), 'hex'),
            bool_and(i.role IN ('current', 'history') AND i.binding_id IS NOT NULL
                AND i.binding_status IS NOT DISTINCT FROM 'matched' AND i.source_generation IS NOT NULL
                AND i.selection_fingerprint IS NOT NULL AND i.guard_fingerprint IS NOT NULL)
        FROM cme_result_input i GROUP BY i.result_id, i.role
    """):
        inputs[result_id][role] = (count, physical, logical, bound)
    exposures = _fetch(cursor, """
        SELECT result_id, exposure_id, input_id FROM cme_result_exposure_input ORDER BY 1, 2, 3
    """)
    return Snapshot(catalog, versions, dict(inputs), exposures)


def _scope(result):
    return tuple(result[key] for key in _INPUT_OWNER_SCOPE)


def _identity_matches(result):
    return result["schema_version"] == "cme_typed_results.v1" and result["identity_hash"] == canonical_hash({
        "kind": DECISION,
        **{key: result[key] for key in (
            "structure_result_id", "history_input_set_hash", "parameter_hash", "algorithm_version", "schema_version",
        )},
    })


def _bound(roles):
    return "current" in roles and all(values[3] for values in roles.values())


def _plan(cursor, before):
    groups = defaultdict(list)
    anchors = set()
    exposed = {result_id for result_id, _, _ in before.exposures}
    for result_id, result in before.versions.items():
        owner_id = result["input_owner_result_id"]
        if owner_id is not None:
            owner = before.versions.get(owner_id)
            if (
                owner is None or owner["input_owner_result_id"] is not None
                or result["result_kind"] != DECISION or result["created_transaction_id"] is None
                or not result["history_input_set_hash"] or _scope(owner) != _scope(result)
                or result_id in before.inputs or not _bound(before.inputs.get(owner_id, {}))
            ):
                raise CompactionError(f"invalid existing input owner for {result_id}")
            anchors.add(owner_id)
        if result["result_kind"] == DECISION:
            groups[_scope(result)].append(result_id)

    pairs = []
    for members in groups.values():
        physical = sorted(set(members) & before.inputs.keys())
        if len(physical) < 2:
            continue
        first = before.versions[physical[0]]
        structure = before.versions.get(first["structure_result_id"])
        if (
            first["created_transaction_id"] is None or not first["history_input_set_hash"] or not first["input_set_hash"]
            or structure is None or structure["result_kind"] != "cme_options_structure"
            or exposed.intersection(members) or any(not _identity_matches(before.versions[item]) for item in members)
            or any(not _bound(before.inputs.get(item, {})) for item in members
                   if before.versions[item]["input_owner_result_id"] is None)
        ):
            continue
        owner_id = min(anchors.intersection(members), default=physical[0])
        signature = {role: (count, logical) for role, (count, _, logical, _) in before.inputs[owner_id].items()}
        if any(signature != {role: (count, logical) for role, (count, _, logical, _) in before.inputs[item].items()}
               for item in physical):
            continue
        peers = [item for item in physical if item != owner_id]
        # The hashes screen candidates. The typed comparison proves equality for
        # each role and ordinal, with equal counts excluding extra owner rows.
        if _fetch(cursor, f"""
            SELECT i.result_id, i.role, i.ordinal FROM cme_result_input i
            LEFT JOIN cme_result_input owner
              ON owner.result_id = %s AND owner.role = i.role AND owner.ordinal = i.ordinal
            WHERE i.result_id = ANY(%s)
              AND (owner.id IS NULL OR ROW({_input_fields('i')}) IS DISTINCT FROM ROW({_input_fields('owner')}))
            LIMIT 1
        """, (owner_id, peers)):
            raise CompactionError(f"input digest disagrees with typed comparison for owner {owner_id}")
        pairs.extend((item, owner_id) for item in peers if item not in anchors)
    return sorted(pairs)


def _apply(cursor, before, pairs, expected_deleted):
    for table in RELATIONS[:2]:
        cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER {IMMUTABLE}")
    cursor.execute("""
        WITH removed AS (
            DELETE FROM cme_result_input WHERE result_id = ANY(%s) RETURNING result_id, role
        )
        SELECT result_id, role, count(*) FROM removed GROUP BY result_id, role
    """, ([alias for alias, _ in pairs],))
    if {(result_id, role): count for result_id, role, count in cursor.fetchall()} != expected_deleted:
        raise CompactionError("deleted input counts differ from the approved plan")
    aliases, owners = map(list, zip(*pairs))
    cursor.execute("""
        UPDATE cme_result_version r SET input_owner_result_id = plan.owner
        FROM unnest(%s::varchar[], %s::varchar[]) AS plan(alias, owner)
        WHERE r.id = plan.alias AND r.input_owner_result_id IS NULL
        RETURNING r.id, r.input_owner_result_id
    """, (aliases, owners))
    if sorted(cursor.fetchall()) != pairs:
        raise CompactionError("updated owner references differ from the approved plan")
    cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    for table in RELATIONS[:2]:
        cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER {IMMUTABLE}")

    expected_versions = before.versions.copy()
    expected_inputs = before.inputs.copy()
    for alias, owner in pairs:
        expected_versions[alias] = dict(expected_versions[alias], input_owner_result_id=owner)
        del expected_inputs[alias]
    # Every retained physical row (including IDs), result header and exposure
    # edge must survive. Earlier typed equality proves each alias still reads
    # the same ordered members for each role through its unchanged owner.
    if _snapshot(cursor) != Snapshot(before.catalog, expected_versions, expected_inputs, before.exposures):
        raise CompactionError("post-write reconciliation failed; all changes rolled back")


def compact(dsn, *, database, apply=False, expect_fingerprint=None):
    if apply != bool(expect_fingerprint) or (apply and not re.fullmatch(r"[a-f0-9]{64}", expect_fingerprint)):
        raise CompactionError("--apply requires a SHA-256 --expect-fingerprint from preview")
    target = parse_dsn(dsn)
    port = target.get("port", "")
    if (
        target.get("dbname") != database or not database or not target.get("host")
        or not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535
        or target.get("service") or target.get("hostaddr")
        or "," in target["host"]
    ):
        raise CompactionError("DSN must name the expected PostgreSQL database and one explicit host and port")

    with closing(psycopg2.connect(dsn, connect_timeout=5)) as connection, connection, connection.cursor() as cursor:
        if apply:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE")
        else:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        cursor.execute("SET LOCAL search_path TO pg_catalog, public")
        cursor.execute("SET LOCAL row_security = off")
        cursor.execute("SET LOCAL TIME ZONE 'UTC'")
        if _fetch(cursor, "SELECT current_database(), current_setting('session_replication_role')") != [
            (database, "origin")
        ]:
            raise CompactionError("unexpected database or session_replication_role")
        if apply:
            # Exclude writers and locking reads. Plain SELECTs keep their committed snapshots.
            cursor.execute("LOCK TABLE cme_result_version, cme_result_input IN EXCLUSIVE MODE")
            cursor.execute("LOCK TABLE cme_result_exposure_input, alembic_version IN SHARE MODE")
        if _fetch(cursor, "SELECT version_num FROM alembic_version") != [(REVISION,)]:
            raise CompactionError(f"expected Alembic revision {REVISION}")

        before = _snapshot(cursor)
        pairs = _plan(cursor, before)
        deleted = {(alias, role): metrics[0] for alias, _ in pairs for role, metrics in before.inputs[alias].items()}
        location, = _fetch(cursor, """
            SELECT oid, inet_server_addr()::text, inet_server_port(), current_setting('port')
            FROM pg_database WHERE datname = current_database()
        """)
        fingerprint = canonical_hash([
            REVISION, target["host"], target["port"], database, location,
            before.catalog, before.versions, before.inputs, before.exposures, pairs,
        ])
        if apply and fingerprint != expect_fingerprint:
            raise CompactionError("preview fingerprint changed; run a fresh preview")
        if apply and pairs:
            _apply(cursor, before, pairs, deleted)

        count = sum(metrics[0] for roles in before.inputs.values() for metrics in roles.values())
        removed = sum(deleted.values())
        decisions = {key for key, row in before.versions.items() if row["result_kind"] == DECISION}
        return {
            "mode": "apply" if apply else "dry-run", "database": database, "fingerprint": fingerprint,
            "structures": len(before.versions) - len(decisions), "decisions": len(decisions),
            "existing_aliases": sum(row["input_owner_result_id"] is not None for row in before.versions.values()),
            "decision_input_sets_after": len(decisions & before.inputs.keys()) - len(pairs),
            "input_rows_before": count, "input_rows_after": count - removed, "input_rows_to_delete": removed,
            "aliases": [{"result_id": alias, "owner_id": owner,
                         "role_counts": {role: values[0] for role, values in before.inputs[alias].items()}}
                        for alias, owner in pairs],
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-database", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expect-fingerprint")
    args = parser.parse_args(argv)
    dsn = os.environ.get("CME_COMPACTION_DSN")
    if not dsn:
        parser.error("CME_COMPACTION_DSN must be set explicitly")
    try:
        result = compact(dsn, database=args.expect_database, apply=args.apply,
                         expect_fingerprint=args.expect_fingerprint)
    except CompactionError as error:
        print(str(error), file=sys.stderr)
        return 1
    except psycopg2.Error as error:
        # libpq diagnostics can echo connection options or credentials.
        print(f"PostgreSQL rejected compaction (SQLSTATE {error.pgcode or 'unavailable'})", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
