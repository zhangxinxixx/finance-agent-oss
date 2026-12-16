from copy import deepcopy
from types import SimpleNamespace

import pytest

from apps.analysis.options.ui_projection import build_cme_ui_projection
from tests.database.test_cme_results import pg as pg_fixture

pg = pg_fixture


def test_precomputed_wall_zero_pin_range_and_signed_expiry_insight_do_not_mutate_source():
    source = dict(parameters=dict(report_p0=4200), gex=dict(netgex_aggregate=dict(gamma_zero=dict(price=4210)),
        by_expiry=dict(DEC26=dict(summary=dict(net_gex=-3,call_gex=0,put_gex=3,total_gex=3),
            gex_top=[dict(strike=4100,call_gex=0,put_gex=3,total_gex=3)]))),
        data_source=dict(expiries=['DEC26']), wall_scores=[
            dict(strike=4300,side='CALL',wall_score=None,pnt=None,wall_type='Pin Wall'),
            dict(strike=4250,side='CALL',wall_score=0,pnt=0,oi=0,oi_change=-1)],
        support_resistance=dict(support=[dict(strike=4100,wall_score=2)],resistance=[dict(strike=4400,wall_score=1)]))
    before = deepcopy(source)
    view = build_cme_ui_projection(source)
    assert source == before
    assert view['directional_walls']['CALL']['strike'] == 4250
    assert view['pin_wall']['strike'] == 4250
    assert view['pin_wall']['delta_oi'] == -1
    assert view['report_price_gamma_relation'] == 'below'
    assert view['analysis_range'] == dict(min=4100,max=4400,source=None)
    assert view['by_expiry']['DEC26']['callTop'] == dict(strike=4100,value=0)
    assert '为负' in view['by_expiry']['DEC26']['direction']
    assert view['by_expiry']['DEC26']['partial'] is False


def test_missing_projection_inputs_remain_unavailable_and_never_invent_zero_or_pin():
    view = build_cme_ui_projection({})
    assert view['directional_walls'] == dict(CALL=None,PUT=None)
    assert view['pin_wall'] is None
    assert view['analysis_range']['min'] is None and view['analysis_range']['max'] is None
    assert view['report_price_gamma_relation'] == 'unavailable'
    assert view['by_expiry'] == {}
    assert view['open_interest'] == dict(call=None,put=None,partial=True,scope='analysis_range')


def test_open_interest_uses_complete_range_rows_instead_of_top_wall_subset():
    source = dict(parameters=dict(analysis_range=dict(strike_min=4000,strike_max=4300)),
                  wall_scores=[dict(strike=4200,side='CALL',oi=99999,wall_score=1)])
    rows = [dict(strike=4000,option_type='CALL',open_interest=120),
            dict(strike=4200,option_type='CALL',open_interest=7),
            SimpleNamespace(strike=4300,option_type='CALL',open_interest=0,data_quality=['zero_oi']),
            dict(strike=4100,option_type='PUT',open_interest=80),
            dict(strike=4400,option_type='PUT',open_interest=90000),
            dict(strike=3900,option_type='CALL',open_interest=None)]
    before = deepcopy(source)
    view = build_cme_ui_projection(source,normalized_rows=rows)
    assert view['open_interest'] == dict(call=127,put=80,partial=False,scope='analysis_range')
    assert source == before
    source['wall_scores'] = []
    assert build_cme_ui_projection(source,normalized_rows=rows)['open_interest'] == view['open_interest']


@pytest.mark.parametrize('bad_oi',[None,-1,True,1.5,float('nan')])
def test_missing_or_invalid_oi_does_not_turn_into_a_partial_sum_or_zero(bad_oi):
    source = dict(parameters=dict(analysis_range=dict(strike_min=4000,strike_max=4400)))
    rows = [dict(strike=4200,option_type='CALL',open_interest=20),
            dict(strike=4300,option_type='CALL',open_interest=bad_oi),
            dict(strike=4200,option_type='PUT',open_interest=0)]
    assert build_cme_ui_projection(source,normalized_rows=rows)['open_interest'] == dict(
        call=None,put=0,partial=True,scope='analysis_range')


def test_oi_total_qualification_is_independent_of_zero_oi_normalization_counter():
    source = dict(parameters=dict(analysis_range=dict(strike_min=4000,strike_max=4400)),
                  normalization=dict(rows_missing_oi=2))
    rows = [dict(strike=4200,option_type=side,open_interest=0,data_quality=['zero_oi']) for side in ('CALL','PUT')]
    assert build_cme_ui_projection(source,normalized_rows=rows,
        open_interest_qualified={'CALL':True,'PUT':True})['open_interest'] == dict(
            call=0,put=0,partial=False,scope='analysis_range')
    assert build_cme_ui_projection(source,normalized_rows=rows,
        open_interest_qualified={'CALL':False,'PUT':True})['open_interest'] == dict(
            call=None,put=0,partial=True,scope='analysis_range')
    assert build_cme_ui_projection({},normalized_rows=rows)['open_interest']['call'] is None


def test_real_worker_prepares_current_scope_oi_and_http_reuses_only_schema_check(pg, monkeypatch, tmp_path):
    import json
    from datetime import UTC, datetime

    from fastapi.testclient import TestClient
    from sqlalchemy import event, select
    from sqlalchemy.orm import Session

    from apps.api.main import app
    from apps.worker.pipelines.cme import run_cme_step
    from database.models.cme_serving import CmeServingDocument
    from database.models.engine import get_db
    from tests.worker.test_cme_nearest_two_worker import _ingest

    engine, _ = pg
    with Session(engine,expire_on_commit=False) as db:
        _ingest(db,monkeypatch,tmp_path,day=21)
        state = _ingest(db,monkeypatch,tmp_path,day=22)
        summary = run_cme_step('option_wall',state,db=db,storage_root=tmp_path,run_id='complete-range-oi')
        assert summary['persistence']['publication_status'] == 'published'
        document = db.scalar(select(CmeServingDocument).where(
            CmeServingDocument.result_id == summary['persistence']['result_id'],
            CmeServingDocument.kind == 'snapshot'))
        expected = dict(call=2400,put=2400,partial=False,scope='analysis_range')
        assert json.loads(document.body_text)['presentation']['open_interest'] == expected
        db.commit()
        class ReaderClockMeta(type):
            def __instancecheck__(cls,value):
                return isinstance(value,datetime)
        class ReaderClock(datetime,metaclass=ReaderClockMeta):
            @classmethod
            def now(cls,tz=None):
                fixed = datetime(2026,10,25,tzinfo=UTC)
                return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)
        # Freeze only default discovery, retaining real generated/PIT timestamps
        # and datetime's constructors and isinstance checks for ORM values.
        monkeypatch.setattr('database.queries.cme_readmodel.datetime',ReaderClock)
        def dependency():
            yield db
        previous = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = dependency
        def forbidden(*args,**kwargs):
            raise AssertionError('HTTP cannot calculate an OI projection')
        monkeypatch.setattr('apps.analysis.options.ui_projection.build_cme_ui_projection',forbidden)
        counts, statements = [], []
        def capture(_conn,_cursor,sql,*_args):
            statements.append(sql)
        try:
            with TestClient(app) as client:
                event.listen(engine,'before_cursor_execute',capture)
                try:
                    for query in ('?date=2026-10-22',''):
                        statements.clear()
                        response = client.get('/api/options/snapshot'+query)
                        assert response.status_code == 200,response.text
                        assert response.json()['presentation']['open_interest'] == expected
                        counts.append(len(statements))
                        assert all(sql.lstrip().upper().startswith('SELECT') for sql in statements)
                        assert not any('dwh_fact_cme_option' in sql.lower() for sql in statements)
                        assert 'cme_publication_head' in statements[-2]
                        assert 'cme_serving_document' in statements[-1]
                        assert sum('pg_catalog' in sql for sql in statements) == int(bool(query))
                finally:
                    event.remove(engine,'before_cursor_execute',capture)
        finally:
            if previous is None:
                app.dependency_overrides.pop(get_db,None)
            else:
                app.dependency_overrides[get_db] = previous
        assert counts == [3, 2]


def test_overview_freezes_summary_risk_priority_and_does_not_mutate_inputs():
    from apps.analysis.options.ui_projection import build_cme_overview_projection

    source = dict(
        data_source=dict(status="FINAL", product="OG", expiries=["DEC26", "JAN27"]),
        analysis=dict(
            synthesis=dict(summary="后台综合判断", risk_points=["同项", "综合风险"]),
            cme_options_agent=dict(summary="次级Agent判断", risk_points=["Agent风险"]),
            pending_reviews=[dict(reason="待复核风险")],
        ),
        data_quality=dict(warnings=["同项", "源质量风险"]),
        calibration=dict(calibration_warnings=["校准风险"]),
        roll_signals=[dict(evidence=["换月证据"])],
        gex=dict(by_expiry={month: dict(summary=dict(net_gex=0), gex_top=[]) for month in ["DEC26", "JAN27"]}),
    )
    decision = dict(
        intraday_strategy=dict(status="available", summary="后台决策判断"), data_quality=dict(warnings=["决策风险"])
    )
    before = deepcopy((source, decision))
    presentation = build_cme_ui_projection(source)
    view = build_cme_overview_projection(source, presentation=presentation, decision=decision)
    assert (source, decision) == before
    aggregate = view["aggregate"]
    assert aggregate["primary_summary"] == dict(label="Agent 综合判断", text="后台综合判断")
    assert aggregate["risk_notices"] == [
        "待复核风险",
        "同项",
        "综合风险",
        "Agent风险",
        "决策风险",
        "源质量风险",
        "校准风险",
        "换月证据",
    ]
    assert aggregate["near_expiry"] == "DEC26" and aggregate["distribution_expiry"] == "JAN27"
    assert view["by_expiry"]["DEC26"]["near_expiry"] == "DEC26"
    assert view["by_expiry"]["DEC26"]["distribution_expiry"] == "DEC26"
    assert "黄金期货（GC）" in aggregate["analyst_readout"][0]["label"]


def test_overview_zero_oi_and_wall_delta_are_present_and_missing_remains_distinct():
    source = dict(
        data_source=dict(expiries=["DEC26"]),
        calibration=dict(
            near_month_vs_next_month=dict(near_total_oi=0, next_total_oi=0, oi_ratio=0), wall_score_delta_1d={"4200": 0}
        ),
        wall_scores=[dict(strike=4200, side="CALL", wall_score=0, oi=0)],
        gex=dict(by_expiry=dict(DEC26=dict(summary={}, gex_top=[]))),
    )
    overview = build_cme_ui_projection(source)["overview"]["aggregate"]
    assert overview["value_rows"][1]["value"] == "持仓比 0.00 倍"
    assert overview["value_rows"][0]["value"] == "看涨 0.00 / 看跌 —"
    assert overview["distribution_expiry"] is None
    assert "远月暂缺" == overview["analyst_readout"][3]["value"]
    source["calibration"] = {}
    missing = build_cme_ui_projection(source)["overview"]["aggregate"]
    assert missing["value_rows"][0]["value"] == "缺历史校准"
    assert "改用 GEX 结构" in missing["value_rows"][1]["detail"]


def test_all_twenty_overview_variants_use_their_own_decision_and_comparison_window():
    from apps.analysis.options.ui_projection import build_cme_overview_projection

    source = dict(data_source=dict(status="PRELIM"), parameters=dict(report_p0=4200))
    presentation = build_cme_ui_projection(source)
    assert presentation["version"] == "cme-presentation.v2"
    assert presentation["overview"]["aggregate"]["primary_summary"]["label"] == "结构数据说明"
    for lookback in range(1, 21):
        decision = dict(
            meta=dict(current_trade_date="2026-10-22", previous_trade_date=f"历史窗口{lookback}"),
            intraday_strategy=dict(status="available", summary=f"已存变体{lookback}判断"),
        )
        overview = build_cme_overview_projection(source, presentation=presentation, decision=decision)["aggregate"]
        assert overview["primary_summary"] == dict(label="决策数据摘要", text=f"已存变体{lookback}判断")
        assert f"历史窗口{lookback} → 2026-10-22" in overview["value_rows"][0]["detail"]
        assert overview["analyst_readout"][-1]["value"] == "预览待确认"


def test_overview_display_rounding_matches_intl_and_does_not_round_source_values():
    source = dict(parameters=dict(report_p0=4200.5), data_source=dict(status='FINAL'),
        wall_scores=[dict(strike=4200.5,side='CALL',wall_score=0,oi=0)])
    before = deepcopy(source)
    overview = build_cme_ui_projection(source)['overview']['aggregate']
    assert overview['level_cards'][0]['value'] == '4,201 点'
    assert '锚点 4,200.5' in overview['report_basis']['detail']
    assert source == before


def test_structure_chart_preserves_zero_missing_side_and_unknown_expiry():
    from apps.analysis.options.ui_projection import _structure_chart
    source = {"trade_date": "2026-10-22", "wall_scores": [
        {"strike": 4000, "side": "CALL", "oi": 0, "delta_oi": None},
        {"strike": 4000, "side": "PUT", "oi": 8, "delta_oi": -2},
        {"strike": 4100, "side": "UNKNOWN", "oi": 100, "delta_oi": 6},
        {"strike": 4200, "side": "CALL", "oi": 3},
        {"strike": 4200, "side": "CALL", "oi": None},
    ]}
    before = deepcopy(source)
    result = _structure_chart(source)
    by_strike = {row["strike"]: row for row in result["rows"]}
    assert 4100 not in by_strike  # unknown-side OI cannot be split into fake call/put values
    assert by_strike[4000]["callOi"] == 0 and by_strike[4000]["totalOi"] == 8
    assert by_strike[4000]["callDelta"] is None and by_strike[4000]["putDelta"] == -2
    assert by_strike[4200]["callOi"] is None and by_strike[4200]["totalOi"] is None
    assert _structure_chart(source, selected_expiry="DEC26")["rows"] == []
    assert source == before
