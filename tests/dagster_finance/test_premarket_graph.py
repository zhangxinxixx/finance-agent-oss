from datetime import date

from dagster_finance.graphs.premarket import MergeSnapshotConfig, _resolve_analysis_trade_date


def test_premarket_uses_the_configured_archive_behind_the_checkout_link(tmp_path, monkeypatch):
    from dagster import job, op

    archive = tmp_path / "archive"
    checkout = tmp_path / "app"
    archive.mkdir()
    checkout.mkdir()
    (checkout / "storage").symlink_to(archive, target_is_directory=True)
    monkeypatch.chdir(checkout)
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(archive))

    @op
    def archive_path(config: MergeSnapshotConfig):
        return config.storage_root

    @job
    def read_archive():
        archive_path()

    assert read_archive.execute_in_process().output_for_node("archive_path") == str(archive)
    explicit = {"ops": {"archive_path": {"config": {"storage_root": str(tmp_path)}}}}
    assert read_archive.execute_in_process(run_config=explicit).output_for_node("archive_path") == str(tmp_path)


def test_analysis_trade_date_uses_freshest_source_anchor() -> None:
    trade_date = _resolve_analysis_trade_date(
        macro_snapshot={"as_of": "2026-07-17"},
        options_snapshot={"trade_date": "2026-07-15"},
        news_snapshot={"daily_market_brief": {"as_of": "2026-07-17T02:34:58+00:00"}},
        fallback_date=date(2026, 7, 18),
    )

    assert trade_date == "2026-07-17"


def test_analysis_trade_date_falls_back_to_options_when_other_sources_are_missing() -> None:
    trade_date = _resolve_analysis_trade_date(
        macro_snapshot=None,
        options_snapshot={"trade_date": "2026-07-15"},
        news_snapshot=None,
        fallback_date=date(2026, 7, 18),
    )

    assert trade_date == "2026-07-15"


def test_analysis_trade_date_uses_fallback_when_source_dates_are_invalid() -> None:
    trade_date = _resolve_analysis_trade_date(
        macro_snapshot={"as_of": "unknown"},
        options_snapshot={},
        news_snapshot={"daily_brief_input_snapshot": {"retrieved_date": None}},
        fallback_date=date(2026, 7, 18),
    )

    assert trade_date == "2026-07-18"
