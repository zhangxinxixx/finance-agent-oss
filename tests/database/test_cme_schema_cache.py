"""Process-local CME catalog cache must not stick when tables are absent."""

import database.queries.cme_observations as observations
import database.queries.cme_readmodel as reader


class _Session:
    def connection(self):
        return object()


def test_schema_catalog_is_cached_only_when_present(monkeypatch):
    state = {"names": [], "calls": 0}

    def fake_inspect(_connection):
        state["calls"] += 1
        names = list(state["names"])

        class _Inspector:
            def get_table_names(self):
                return names

        return _Inspector()

    monkeypatch.setattr(reader, "inspect", fake_inspect)
    monkeypatch.setattr(observations, "inspect", fake_inspect)
    reader._SCHEMA_READY = False
    observations._SCHEMA_READY = False
    observations._DOCUMENT_SCHEMA_READY = False
    try:
        assert reader._schema_ready(_Session()) is False
        assert reader._schema_ready(_Session()) is False
        assert state["calls"] == 2

        state["names"] = list(reader._REQUIRED)
        state["calls"] = 0
        assert reader._schema_ready(_Session()) is True
        assert reader._schema_ready(_Session()) is True
        assert state["calls"] == 1

        state["names"] = []
        state["calls"] = 0
        assert observations._schema_ready(_Session()) is False
        assert observations._schema_ready(_Session()) is False
        assert state["calls"] == 2

        required = {table.name for table in observations.CME_OBSERVATION_TYPED_TABLES}
        required.add(observations.CmeSourceSelectionGuard.__tablename__)
        state["names"] = list(required)
        state["calls"] = 0
        assert observations._schema_ready(_Session()) is True
        assert observations._schema_ready(_Session()) is True
        assert state["calls"] == 1

        state["names"] = []
        state["calls"] = 0
        assert observations._document_schema_ready(_Session()) is False
        assert observations._document_schema_ready(_Session()) is False
        assert state["calls"] == 2

        state["names"] = [observations.CmeObservationDocument.__tablename__]
        state["calls"] = 0
        assert observations._document_schema_ready(_Session()) is True
        assert observations._document_schema_ready(_Session()) is True
        assert state["calls"] == 1
    finally:
        reader._SCHEMA_READY = False
        observations._SCHEMA_READY = False
        observations._DOCUMENT_SCHEMA_READY = False


def test_schema_catalog_cache_is_isolated_per_engine(monkeypatch):
    class _Conn:
        def __init__(self, engine, tables):
            self.engine = engine
            self.tables = tables

    class _BoundSession:
        def __init__(self, conn):
            self._conn = conn

        def connection(self):
            return self._conn

    class _FakeEngine:
        pass

    ready_engine = _FakeEngine()
    blank_engine = _FakeEngine()
    calls = []

    def fake_inspect(conn):
        calls.append(conn.engine)

        class _Inspector:
            def get_table_names(self):
                return list(conn.tables)

        return _Inspector()

    monkeypatch.setattr(reader, "inspect", fake_inspect)
    monkeypatch.setattr(observations, "inspect", fake_inspect)
    reader._SCHEMA_READY = False
    observations._SCHEMA_READY = False
    observations._DOCUMENT_SCHEMA_READY = False
    try:
        obs_tables = {table.name for table in observations.CME_OBSERVATION_TYPED_TABLES}
        obs_tables.add(observations.CmeSourceSelectionGuard.__tablename__)
        doc_tables = {observations.CmeObservationDocument.__tablename__}

        assert reader._schema_ready(_BoundSession(_Conn(ready_engine, reader._REQUIRED))) is True
        assert reader._schema_ready(_BoundSession(_Conn(ready_engine, reader._REQUIRED))) is True
        assert reader._schema_ready(_BoundSession(_Conn(blank_engine, ()))) is False
        assert calls == [ready_engine, blank_engine]

        calls.clear()
        assert observations._schema_ready(_BoundSession(_Conn(ready_engine, obs_tables))) is True
        assert observations._schema_ready(_BoundSession(_Conn(ready_engine, obs_tables))) is True
        assert observations._schema_ready(_BoundSession(_Conn(blank_engine, ()))) is False
        assert calls == [ready_engine, blank_engine]

        calls.clear()
        assert observations._document_schema_ready(_BoundSession(_Conn(ready_engine, doc_tables))) is True
        assert observations._document_schema_ready(_BoundSession(_Conn(ready_engine, doc_tables))) is True
        assert observations._document_schema_ready(_BoundSession(_Conn(blank_engine, ()))) is False
        assert calls == [ready_engine, blank_engine]
    finally:
        reader._SCHEMA_READY = False
        observations._SCHEMA_READY = False
        observations._DOCUMENT_SCHEMA_READY = False
