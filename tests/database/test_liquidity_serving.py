from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from apps.features.macro.liquidity_projection import build_liquidity_projection
from database.migrations.runtime import build_alembic_config
from database.queries.macro_results import load_macro_result
from database.queries.macro_serving import (
    MacroServingError,
    persist_liquidity_view,
    read_liquidity_view,
)
from tests.database.test_macro_serving import _seed_result


@pytest.fixture
def store(tmp_path: Path):
    url = f"sqlite:///{tmp_path / 'liquidity-serving.sqlite'}"
    command.upgrade(build_alembic_config(url), "head")
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    yield engine
    engine.dispose()


def test_liquidity_view_is_immutable_exact_parent_and_old_result_is_unavailable(store):
    generated_at = datetime(2026, 10, 31, 12, tzinfo=UTC)
    with Session(store) as session:
        result = _seed_result(session)
        # Existing typed results can be served by the new framework only after
        # the background document exists; a read path never rebuilds it.
        assert read_liquidity_view(session, result_id=result.result_id) is None
        typed = load_macro_result(session, result.result_id)
        view = build_liquidity_projection(typed)
        document = persist_liquidity_view(
            session, result_id=result.result_id, view=view, generated_at=generated_at
        )
        assert document.template_version == "liquidity_view.v1"
        assert read_liquidity_view(session, result_id=result.result_id)["result_id"] == result.result_id

        bad = deepcopy(view)
        bad["groups"]["quantity"]["metrics"][0]["status"] = "available"
        with pytest.raises(MacroServingError, match="identity_mismatch|typed result"):
            persist_liquidity_view(
                session,
                result_id=result.result_id,
                view=bad,
                generated_at=generated_at,
            )

        bad_parent = deepcopy(view)
        bad_parent["parent"]["result_id"] = "different-parent"
        with pytest.raises(MacroServingError, match="value differs from typed result"):
            persist_liquidity_view(
                session,
                result_id=result.result_id,
                view=bad_parent,
                generated_at=generated_at,
            )
