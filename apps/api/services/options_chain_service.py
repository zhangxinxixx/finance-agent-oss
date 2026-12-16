"""Paginated strike rows from the bulletin pinned to the displayed CME record."""
from __future__ import annotations

from datetime import date
from math import ceil, floor
from statistics import median

from sqlalchemy import and_, case, func, select
from sqlalchemy.exc import SQLAlchemyError

from apps.api.services.options_service import (
    CmeOptionsReadError, _committed_reader, get_options_snapshot, get_options_snapshot_with_observation, with_observation_fallback,
)
from apps.api.services.options_expiry_projection import active_expiry_window
from database.models.cme_evidence import CmeSelectedEvidenceFact
from database.models.cme_results import CmeContract, CmeResultInput, CmeStrike, CmeWall
from database.models.warehouse_sources import CmeOptionFact


def _bulletin_facts(snapshot, observation):
    fact = CmeOptionFact
    if observation:
        ids = [i for ref in snapshot["selected_source_refs"] for i in ref["warehouse_fact_ids"]]
    else:
        # The model inputs may cover only two months. Their evidence binding
        # pins every fact in the same bulletin, including the third month.
        current = (CmeResultInput.result_id == snapshot["snapshot_id"], CmeResultInput.role == "current")
        bindings = select(CmeResultInput.binding_id).where(*current).distinct()
        ids = select(CmeSelectedEvidenceFact.warehouse_fact_id).where(
            CmeSelectedEvidenceFact.binding_id.in_(bindings)
        ).union(select(CmeResultInput.warehouse_fact_id).where(*current, CmeResultInput.binding_id.is_(None)))
    return select(
        fact.expiry, fact.strike, fact.option_type, fact.open_interest, fact.oi_change,
        fact.total_volume, fact.block_volume, fact.pnt_volume, fact.settlement, fact.delta,
    ).where(fact.id.in_(ids), fact.trade_date == date.fromisoformat(snapshot["trade_date"]),
            fact.product_code == "OG")


def _strike_anchor(session, snapshot, bulletin):
    params = snapshot.get("parameters") or {}
    for field in ("report_p0", "p0", "f_value"):
        price = params.get(field)
        if price is not None and price > 0:
            return price, field
    # Observation documents contain no underlying price. Centre their safety
    # window on the median listed strike and expose this provenance separately.
    strikes = session.scalars(select(bulletin.c.strike).distinct()).all()
    if not strikes:
        raise CmeOptionsReadError("source_not_ready")
    return median(strikes), "median_listed_strike"


def _complete_sum(column):
    """A missing bulletin measure makes its aggregate unknown."""
    return case((func.count(column) == func.count(), func.sum(column)))


def _strike_rows(legs):
    c = legs.c
    columns = [c.expiry, c.strike]
    for side in ("CALL", "PUT"):
        for key, measure in (("oi", c.open_interest), ("delta_oi", c.oi_change),
                             ("settlement", c.settlement), ("delta", c.delta)):
            if key == "delta" and side == "PUT":
                measure = -func.abs(measure)
            columns.append(func.max(case((c.option_type == side, measure))).label(f"{side.lower()}_{key}"))
    for key, measure in (("total_oi", c.open_interest), ("delta_oi", c.oi_change),
                         ("volume", c.total_volume), ("block", c.block_volume), ("pnt", c.pnt_volume)):
        columns.append(_complete_sum(measure).label(key))
    return select(*columns).group_by(c.expiry, c.strike).subquery()


def _enriched_rows(rows, result_id, side):
    c = rows.c
    contract = CmeContract
    iv = select(
        contract.f_expiry.label("expiry"), contract.f_strike.label("strike"),
        *(func.max(case((contract.f_option_type == leg, contract.f_iv))).label(f"{leg.lower()}_iv")
          for leg in ("CALL", "PUT")),
    ).where(contract.result_id == result_id, contract.exposure_ordinal.is_not(None))
    if side != "ALL":
        iv = iv.where(contract.f_option_type == side)
    iv = iv.group_by(contract.f_expiry, contract.f_strike).subquery()

    wall = CmeWall
    # Prefer the main research score when both it and a full-chain score exist.
    priority = case((wall.family == "scored_walls", 0), (wall.family == "full_chain_scored_walls", 1), else_=2)
    walls = select(
        wall.f_wall_expiry.label("expiry"), wall.f_wall_strike.label("strike"),
        wall.f_wall_score.label("wall_score"), wall.f_wall_wall_type.label("wall_type"),
        func.row_number().over(partition_by=(wall.f_wall_expiry, wall.f_wall_strike),
                               order_by=(priority, wall.f_wall_score.desc().nulls_last(),
                                         wall.family, wall.ordinal)).label("rank"),
    ).where(wall.result_id == result_id).subquery()
    strike = CmeStrike
    gex = {"ALL": strike.f_net_gex, "CALL": strike.f_call_gex, "PUT": -strike.f_put_gex}[side]
    return (select(rows, iv.c.call_iv, iv.c.put_iv, gex.label("gex"), walls.c.wall_score, walls.c.wall_type)
            .outerjoin(iv, and_(iv.c.expiry == c.expiry, iv.c.strike == c.strike))
            .outerjoin(strike, and_(strike.result_id == result_id, strike.f_expiry == c.expiry,
                                    strike.f_strike == c.strike))
            .outerjoin(walls, and_(walls.c.expiry == c.expiry, walls.c.strike == c.strike, walls.c.rank == 1)))


def _read_chain(session, snapshot, *, expiry, side, strike_min, strike_max, sort_by, sort_dir, page, limit):
    observation = snapshot.get("record_kind") == "observation"
    bulletin = _bulletin_facts(snapshot, observation).subquery()
    anchor, source = _strike_anchor(session, snapshot, bulletin)
    lower, upper = ceil(anchor - 2000), floor(anchor + 2000)
    band = select(bulletin).where(bulletin.c.strike.between(lower, upper)).subquery()
    totals = dict(session.execute(select(band.c.expiry, _complete_sum(band.c.open_interest))
                                  .group_by(band.c.expiry)).tuples().all())
    selected, active, total_oi = active_expiry_window(totals, snapshot["trade_date"])
    legs = select(band).where(band.c.expiry.in_(selected))
    if expiry is not None:
        legs = legs.where(band.c.expiry == expiry.strip().upper())
    if side != "ALL":
        legs = legs.where(band.c.option_type == side)
    if strike_min is not None:
        legs = legs.where(band.c.strike >= strike_min)
    if strike_max is not None:
        legs = legs.where(band.c.strike <= strike_max)
    rows = _strike_rows(legs.subquery())
    count, window_oi = session.execute(select(func.count(), _complete_sum(rows.c.total_oi))).one()
    if not count:
        window_oi = 0

    if observation:
        from sqlalchemy import null

        query = select(rows, *(null().label(key) for key in ("call_iv", "put_iv", "gex", "wall_score", "wall_type")))
    else:
        query = _enriched_rows(rows, snapshot["snapshot_id"], side)
    sort = query.selected_columns[sort_by]
    order = sort.asc() if sort_dir == "asc" else sort.desc()
    query = query.order_by(order.nulls_last(), rows.c.expiry, rows.c.strike).limit(limit).offset((page - 1) * limit)
    # Avoid binding offsets outside SQL integer range for empty/out-of-range pages.
    items = [dict(row) for row in session.execute(query).mappings()] if (page - 1) * limit < count else []
    return {
        "trade_date": snapshot["trade_date"], "record_kind": "observation" if observation else "research",
        "snapshot_id": snapshot["snapshot_id"],
        "anchor_price": anchor, "anchor_source": source, "strike_band": {"min": lower, "max": upper},
        "selected_expiries": selected,
        "expiry_summaries": [{"expiry": e, "total_oi": totals[e], "oi_share": totals[e] / total_oi if total_oi else None}
                             for e in active],
        "total_chain_oi": total_oi, "window_oi": window_oi,
        "window_oi_share": window_oi / total_oi if total_oi and window_oi is not None else None,
        "total_rows": count, "page": page, "limit": limit, "items": items,
    }


def get_options_chain(date_str=None, *, db=None, include_observation_fallback=False, **filters):
    if include_observation_fallback:
        snapshot = get_options_snapshot_with_observation(date_str, db=db)
    else:
        snapshot = with_observation_fallback(get_options_snapshot(date_str, db=db), date_str, db=db)
    if snapshot is None:
        return None
    try:
        with _committed_reader(db) as session:
            if session is None:
                raise CmeOptionsReadError("database_unavailable")
            return _read_chain(session, snapshot, **filters)
    except SQLAlchemyError:
        raise CmeOptionsReadError("database_unavailable") from None
