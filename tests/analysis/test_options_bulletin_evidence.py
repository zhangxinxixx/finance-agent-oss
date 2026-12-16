from datetime import datetime
from pathlib import Path

import fitz
import pytest

from apps.analysis.options.bulletin_evidence import _calendar, _chain, _inspect, required_day
from apps.analysis.options.main_report import validate_chapters
from scripts.enhance_options_report import generate_warehouse_report

PG64 = next((Path(__file__).resolve().parents[1] / "fixtures/cme_repository").glob("Section64_*.pdf"))


def test_beijing_natural_day_including_sunday_and_holiday():
    assert required_day(datetime.fromisoformat("2026-11-22T16:01:00+00:00")) == "2026-11-22"
    assert required_day(datetime.fromisoformat("2026-11-27T09:00:00+08:00")) == "2026-11-26"
    with pytest.raises(ValueError, match="strict Beijing D-1"):
        generate_warehouse_report(None, {"trade_date": "2000-01-01"}, storage_root=None, gateway=None)


def test_strict_controls_read_the_printed_total_even_when_legacy_parser_fills_blank(tmp_path):
    day = "2026-05-06"
    with fitz.open(PG64) as doc:
        with pytest.raises(ValueError, match="observed 2026-05-06"):
            _inspect(doc, "PG64", "2026-05-07")
        months = _calendar(doc[0], day)
        detail, checks = _chain(PG64, doc, months)
        assert len(checks) == 16 and len(detail) == 1963
        control = next(c for c in checks if c["field"] == "pnt_volume" and c["actual"] > 0)
        page = doc[control["source_page"] - 1]
        words = page.get_text("words")
        # Redact exactly the printed PNT count on the official TOTAL line.
        number = control["expected"]
        positions = [
            w
            for w in words
            if w[4].replace(",", "") == str(number) and any(t[4] == "TOTAL" and abs(t[1] - w[1]) < 3 for t in words)
        ]
        assert len(positions) == 1
        page.add_redact_annot(fitz.Rect(positions[0][:4]))
        page.apply_redactions()
        edited = tmp_path / "missing-PNT.pdf"
        doc.save(edited)
    with fitz.open(edited) as doc, pytest.raises(ValueError, match="pnt_volume.*TOTAL=None"):
        _chain(edited, doc, months)
    with fitz.open(edited) as doc, pytest.raises(ValueError, match="pnt_volume.*TOTAL=None"):
        _chain(edited, doc, months, allow_unprinted_pnt=True)
    with fitz.open(edited) as doc:
        _, holdings = _chain(edited, doc, months, holdings_only=True)
        def totals(entries):
            return {(c["expiry"], c["side"], c["field"], c["source_page"]): (c["actual"], c["expected"])
                    for c in entries if c["field"] in ("open_interest", "oi_change")}
        assert len(holdings) == 8 and totals(holdings) == totals(checks)


@pytest.mark.parametrize("missing_oi", [0, 7])
def test_settlement_metrics_require_coverage_of_every_nonzero_position(missing_oi):
    from apps.analysis.options.bulletin_model import settlement_metrics
    from apps.features.options.black76 import black76_price

    contracts, rows = {}, []
    for expiry, last, days in (("JAN27", "2026-12-28", 19), ("FEB27", "2027-01-26", 48)):
        contracts[expiry] = dict(F=4000, expiry=last + "T12:30:00-06:00", underlying="GC FEB27")
        for strike in (3920, 4000, 4080):
            for side in ("PUT", "CALL"):
                rows.append(dict(expiry=expiry, strike=strike, option_type=side, open_interest=12,
                                 oi_change=1, regular_volume=0,
                                 settlement=black76_price(4000, strike, .25, days / 365, side, .04)))
    rows.append(dict(expiry="JAN27", strike=3000, option_type="CALL", settlement=.1,
                     open_interest=missing_oi, oi_change=0, regular_volume=0))
    data = settlement_metrics(dict(contracts=contracts, trade_date="2026-12-09", validation=[{}] * 8), rows)
    near, far = data["months"]
    assert near["atm_iv"] == pytest.approx(.25)
    assert near["modelled_rows"] == 6 and near["rows"] == 7
    assert near["open_interest"] - near["modelled_oi"] == missing_oi
    assert far["net_gex"] == pytest.approx(0, abs=.1)
    if missing_oi:
        assert near["net_gex"] is data["net_gex"] is data["gamma_flips"] is None
    else:
        assert near["net_gex"] == pytest.approx(0, abs=.1)
        assert data["net_gex"] == pytest.approx(0, abs=.1)


def test_settlement_archive_binds_the_edition_and_observation_clock(tmp_path, monkeypatch):
    import json
    from datetime import UTC, timedelta
    from types import SimpleNamespace
    from apps.analysis.options import settlement_publication as store

    day, sha = "2026-12-09", "a" * 64
    available = datetime(2026, 12, 10, 13, tzinfo=UTC)
    raw = SimpleNamespace(report_date=day, sha256=sha)
    interest = dict(trade_date=day, source_sha256=sha, phase="PRELIMINARY")
    result = dict(schema_version=store.SCHEMA, trade_date=day, phase="PRELIMINARY",
                  available_at=available.isoformat(), sources={"PG64": {"sha256": sha}})
    target = store._path(tmp_path, day, sha)
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(result))
    monkeypatch.setattr(store, "download_cme_pdf", lambda **kw: pytest.fail("repeat downloaded PG62"))
    assert store.publish_settlement_metrics(tmp_path, raw) == (result, False)
    assert store.read_settlement_metrics(tmp_path, interest, available) == result
    assert store.read_settlement_metrics(tmp_path, interest, available - timedelta(microseconds=1)) is None
    assert store.read_settlement_metrics(tmp_path, {**interest, "phase": "FINAL"}, available) is None
    assert store.read_settlement_metrics(tmp_path, {**interest, "source_sha256": "b"*64}, available) is None


def test_new_settlement_edition_fetches_once_across_a_calculation_retry(tmp_path, monkeypatch):
    from apps.analysis.options import bulletin_evidence, bulletin_model, settlement_publication as store
    from apps.collectors.cme.downloader import CmeRawFile, build_daily_bulletin_url, bulletin_archive_path

    day = "2026-05-06"
    def receipt(section, sha):
        name = bulletin_evidence.SECTIONS[section]
        return CmeRawFile("cme", name, build_daily_bulletin_url(name), bulletin_archive_path(name, day, sha).as_posix(),
                          sha, day, 42, "2026-05-07T06:00:00+00:00", "pdf")

    pg64, pg62 = receipt("PG64", "a" * 64), receipt("PG62", "b" * 64)
    fetches = []
    def fetch(**kwargs):
        fetches.append(kwargs)
        return pg62

    def inspect(paths, *, day, holdings_only):
        assert paths == {"PG64": tmp_path / pg64.raw_path, "PG62": tmp_path / pg62.raw_path}
        assert day == pg64.report_date and holdings_only
        return dict(stage="PRELIMINARY", bulletin="88", validation=[], sources={
            section: {"sha256": raw.sha256, "bytes": raw.bytes}
            for section, raw in (("PG62", pg62), ("PG64", pg64))}), []

    def interrupted(*_):
        raise RuntimeError("interrupted calculation")

    monkeypatch.setattr(store, "download_cme_pdf", fetch)
    monkeypatch.setattr(bulletin_evidence, "inspect_pair", inspect)
    monkeypatch.setattr(bulletin_model, "settlement_metrics", interrupted)
    with pytest.raises(RuntimeError, match="interrupted calculation"):
        store.publish_settlement_metrics(tmp_path, pg64)
    assert not store._path(tmp_path, day, pg64.sha256).exists()
    monkeypatch.setattr(bulletin_model, "settlement_metrics", lambda *_: {"net_gex": 0})
    result, created = store.publish_settlement_metrics(tmp_path, pg64)
    assert created and result["net_gex"] == 0
    assert store.publish_settlement_metrics(tmp_path, pg64) == (result, False)
    assert fetches == [{"storage_root": tmp_path, "section_file": pg62.section, "max_attempts": 1}]


def test_partial_narrative_blocked():
    with pytest.raises(ValueError, match="eight ordered"):
        validate_chapters("# 本期研究\n\n## 模型\n只有摘要。", {})


def test_current_pg64_without_companion_stops_before_model(tmp_path, monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace
    from apps.analysis.options import bulletin_evidence as source
    from apps.analysis.options import bulletin_model

    day = "2026-05-06"
    digest = sha256(PG64.read_bytes()).hexdigest()
    snap = {"trade_date": day, "data_source": {"source_refs": [{"role": "current", "raw_sha256": digest}]}}
    monkeypatch.setattr(source, "required_day", lambda _: day)
    monkeypatch.setattr(
        "database.queries.cme_readmodel.read_cme_published_document",
        lambda *args, **kwargs: SimpleNamespace(status="available", content=snap, result_id="current"),
    )

    def download(*, section_file, storage_root, max_attempts):
        if section_file == source.SECTIONS["PG62"]:
            raise RuntimeError("PG62 official download unavailable")
        return SimpleNamespace(report_date=day, date_source="pdf", sha256=digest, raw_path=str(PG64))

    monkeypatch.setattr(source, "download_cme_pdf", download)
    monkeypatch.setattr(
        bulletin_model, "build_model", lambda *args: pytest.fail("model invoked before paired evidence")
    )
    provider = SimpleNamespace(name="cockpit", default_model="gpt-6.2-astra")
    gateway = SimpleNamespace(config=SimpleNamespace(get_provider=lambda: provider, fallback_providers=[]))
    with pytest.raises(RuntimeError, match="PG62 official download unavailable"):
        generate_warehouse_report(None, snap, storage_root=tmp_path, gateway=gateway)
    assert not (tmp_path / "outputs").exists()


def test_short_month_labels_require_both_sides_and_matching_dated_expiry() -> None:
    from apps.analysis.options.main_report import PROMPT

    audit = {"contracts": {
        "JAN27": {"F": 3745.8, "expiry": "2026-12-28T12:30:00-06:00"},
        "FEB27": {"F": 3745.8, "expiry": "2027-01-26T12:30:00-06:00"},
    }}
    headings = [line for line in PROMPT.read_text().splitlines() if line.startswith("## ")]
    bodies = [
        "GC 3745.8",
        "| 1月 | 看涨 | 110 |\n| 1月 | 看跌 | 60 |\n| 2月 | 看涨 | 120 |\n| 2月 | 看跌 | 65 |",
        "IV 25Δ 与 10Δ\n| 2027年1月 | 2026-12-28 12:30 |\n| 2027年2月 | 2027-01-26 12:30 |",
        "GEX", "两种解释", "支撑与阻力", "区间、向上或向下的失效条件", "初版",
    ]
    report = "\n\n".join(f"{h}\n{b}" for h, b in zip(headings, bodies, strict=True))
    validate_chapters(report, audit)
    for broken in (
        report.replace("| 1月 | 看涨", "| 11月 | 看涨"),
        report.replace("| 2月 | 看跌", "| 2月 | 看涨"),
        report.replace("2027年1月", "2026年1月"),
        report.replace("2026-12-28", "2026-12-29"),
        report.replace("2027-01-26", "缺失"),
        report.replace("| 1月 | 看涨", "2026年1月\n| 1月 | 看涨"),
    ):
        with pytest.raises(ValueError, match="分月看涨与看跌持仓"):
            validate_chapters(broken, audit)


def test_validate_chapters_edition_consistency_preserves_fixture_and_rejects_mislabeled_stage() -> None:
    from apps.analysis.options.main_report import PROMPT, build_prompt

    headings = [line for line in PROMPT.read_text(encoding="utf-8").splitlines() if line.startswith("## ")]

    def make_md(closing: str) -> str:
        bodies = [
            "GC 4700",
            "JUN26 和 JUL26",
            "IV 25Δ 与 10Δ",
            "GEX",
            "扫止损与重新配置两种解释",
            "支撑与阻力",
            "区间、向上或向下的失效条件",
            closing,
        ]
        return "\n\n".join(f"{h}\n{b}" for h, b in zip(headings, bodies, strict=True))

    audit_prelim = {"stage": "PRELIMINARY", "contracts": {"JUN26": {"F": 4700}}}
    validate_chapters(make_md("初版结算后的声明不能回写本期持仓；终版若修订增仓，再改判断"), audit_prelim)
    validate_chapters(make_md("当前 PRELIM 等待 FINAL 修订"), audit_prelim)
    with pytest.raises(ValueError, match="mislabeled|mislabels PRELIMINARY"):
        validate_chapters(make_md("本报告依据 FINAL 终版整理"), audit_prelim)

    audit_final = {"stage": "FINAL", "contracts": {"JUN26": {"F": 4700}, "JUL26": {"F": 4700}}}
    validate_chapters(make_md("FINAL 终版"), audit_final)
    localized = (make_md("终版").replace("JUN26 和 JUL26", "2026 年 6 月、2026年7月")
                 .replace("IV 25Δ 与 10Δ", "隐含波动率，25Δ 与 10Δ")
                 .replace("GEX", "看涨取正、看跌取负，期货变动1%的净暴露"))
    validate_chapters(localized, audit_final)
    equivalent = localized.replace("看涨取正、看跌取负，期货变动1%的净暴露",
                                   "期货变动1%时的净伽马名义暴露，按看涨为正、看跌为负给公开持仓赋号。")
    validate_chapters(equivalent, audit_final)
    for broken in (equivalent.replace("看跌为负", "看跌为正"), equivalent.replace("1%", "10%")):
        with pytest.raises(ValueError, match="库存敏感与价格弹性"):
            validate_chapters(broken, audit_final)
    with pytest.raises(ValueError, match="分月看涨与看跌持仓"):
        validate_chapters(localized.replace("2026年7月", "2025年7月"), audit_final)
    with pytest.raises(ValueError, match="库存敏感与价格弹性"):
        validate_chapters(localized.replace("看涨取正、看跌取负，期货变动1%的净暴露", "合计净暴露"), audit_final)
    with pytest.raises(ValueError, match="mislabels FINAL"):
        validate_chapters(make_md("PRELIM 初版尚未修订"), audit_final)

    research = make_md("终版若修订 3250 看跌的增仓，重新配置的读法就要改")
    assert "PG62" not in research and "SHA" not in research
    validate_chapters(research, audit_prelim)

    instructions, _, _ = build_prompt({
        "edition_context": {"prior": True},
        "control_review": {"passed": 13, "not_printed": ["pnt"]},
        "editorial_review": True,
    }).partition("\n{")
    assert "数据护照" not in instructions
    assert "SHA" not in instructions
    assert "WallScore" not in instructions
    assert "保护成本" in instructions
    assert "改变判断" in instructions
    assert "**盘面**" in instructions
    assert "第一句写本期期货在什么价位" not in instructions
    assert "解释偏斜扩大" in instructions


def test_side_inventory_uses_all_strikes_separately_from_nearby_flow():
    from apps.analysis.options.main_report import inventory_by_side

    contracts = {"JAN27": {"F": 3700}, "FEB27": {"F": 3700}}
    rows = [dict(expiry="JAN27", option_type="PUT", strike=k, open_interest=oi, oi_change=change)
            for k, oi, change in [(3600, 31, 5), (3650, 44, -1), (3695, 20, 4), (2800, 300, -9),
                                  (3700, 501, 6), (3800, 35, 2), (3825, 0, -5)]]
    rows += [dict(rows[0], expiry="FEB27", open_interest=1000), dict(rows[1], option_type="CALL", open_interest=700)]
    results = {(r["expiry"], r["side"]): r for r in inventory_by_side(contracts, rows)}
    jan_put = results["JAN27", "PUT"]
    assert ("FEB27", "CALL") not in results
    assert jan_put["columns"][:3] == ["strike", "open_interest", "oi_change"]
    # Keep the entire ladder, including the settlement strike and a fully closed position.
    assert [row[:3] for row in jan_put["strikes"]] == [
        [2800, 300, -9], [3600, 31, 5], [3650, 44, -1], [3695, 20, 4],
        [3700, 501, 6], [3800, 35, 2], [3825, 0, -5],
    ]
    assert [r["strike"] for r in jan_put["below"]] == [2800, 3650, 3600]
    assert [r["strike"] for r in jan_put["above"]] == [3800]
    assert (jan_put["near_100_oi_change"], jan_put["outside_100_oi_change"]) == (16, -14)
    assert results["FEB27", "PUT"]["below"][0]["open_interest"] == 1000
    assert results["JAN27", "CALL"]["below"][0]["open_interest"] == 700


def test_editorial_reuse_checks_identity_and_frozen_inputs():
    from types import SimpleNamespace
    from scripts.enhance_options_report import _verified_research_input

    packet = {"trade_date": "2026-12-10", "stage": "PRELIMINARY", "inventory_binding": "bound",
              "sources": {"PG62": {"sha256": "futures"}, "PG64": {"sha256": "options"}}}
    original = {"run_id": "old", "snapshot_id": "edition", "cme_main_analysis": packet}
    completed = SimpleNamespace(run_id="old", context={"input_payload": original})
    assert _verified_research_input(completed, "edition", packet) == original
    for change in [{"inventory_binding": "unbound"}, {"stage": "FINAL"},
                   {"sources": {**packet["sources"], "PG64": {"sha256": "other"}}}]:
        with pytest.raises(ValueError, match="different frozen inputs"):
            _verified_research_input(completed, "edition", {**packet, **change})
    with pytest.raises(ValueError, match="different frozen inputs"):
        _verified_research_input(completed, "other", packet)


def test_full_research_completion_has_room_for_reasoning_and_all_eight_chapters():
    from types import SimpleNamespace
    from apps.analysis.options.llm_conclusion import invoke_options_llm

    received = {}

    def capture(**request):
        received.update(request)
        return SimpleNamespace(content="## 一句话主判断与期货盘面\n\n**盘面** 保护成本上升。",
                               model="gpt-6.3-astra", provider="cockpit", latency_ms=1, usage={})

    invoke_options_llm({"trade_date": "2026-12-10", "cme_main_analysis": {"stage": "PRELIMINARY"}},
                       gateway=SimpleNamespace(chat_sync=capture))
    assert "max_tokens" not in received and "max_completion_tokens" not in received
    assert received["request_timeout"] == 600
    assert received["max_retries"] == 0
    assert received["messages"][1]["content"].count("\n## ") == 8
