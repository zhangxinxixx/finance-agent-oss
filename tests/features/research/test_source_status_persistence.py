from apps.features.research.source_health import persisted_core_source_status


def test_quiet_core_source_health_is_ready_without_an_error_message() -> None:
    for source_health in ("HEALTHY", "EXPECTED_STALE", "WAITING_RELEASE"):
        status, error_message = persisted_core_source_status({
            "source_health": source_health,
            "alert_required": False,
            "reason": source_health,
        })
        assert status == "ready"
        assert error_message is None


def test_failed_and_unknown_core_sources_stay_errors() -> None:
    status, error_message = persisted_core_source_status({
        "source_health": "FAILED",
        "alert_required": True,
        "reason": "fedwatch_collector_not_configured; gold_options_odds_are_not_FedWatch",
    })
    assert status == "error"
    assert error_message == "fedwatch_collector_not_configured; gold_options_odds_are_not_FedWatch"

    status, error_message = persisted_core_source_status({
        "source_health": "UNKNOWN",
        "alert_required": True,
        "reason": "release_schedule_unverified",
    })
    assert status == "error"
    assert error_message == "release_schedule_unverified"


def test_alert_required_overrides_a_quiet_health_label() -> None:
    status, error_message = persisted_core_source_status({
        "source_health": "EXPECTED_STALE",
        "alert_required": True,
        "reason": "MISSING",
    })
    assert status == "error"
    assert error_message == "MISSING"
