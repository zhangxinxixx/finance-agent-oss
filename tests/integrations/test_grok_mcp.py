import json
import os
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from apps.api.services.grok_alert_service import list_pending_grok_translations
from apps.integrations.grok_mcp.server import Server
from database.migrations.runtime import run_database_migrations
from database.models.warehouse_sources import NewsItemFact


def msg(identifier, method, **params):
    return {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params}


def call(identifier, name, **arguments):
    return msg(identifier, "tools/call", name=name, arguments=arguments)


def body(response):
    return json.loads(response["result"]["content"][0]["text"])


ALERT = {"title": "黄金与美元", "url": "https://www.federalreserve.gov/releases/fixture",
         "publisher": "美联储", "published_at": "2026-11-25T12:30:00Z"}


@pytest.mark.parametrize("version", ["2024-11-05", "2025-03-26"])
def test_stdio_ingest_and_pending(tmp_path, version):
    root = tmp_path / "store"
    url = f"sqlite:///{tmp_path / 'mcp.sqlite'}"
    run_database_migrations(url)
    messages = [
        msg(1, "initialize", protocolVersion=version, capabilities={}, clientInfo={"name": "test", "version": "1"}),
        {"jsonrpc": "2.0", "method": "notifications/initialized"}, msg(2, "tools/list"), msg(3, "ping"),
        call(4, "get_system_health"), call(5, "submit_grok_alerts", alerts=[ALERT]),
        call(6, "submit_grok_alerts", alerts=[ALERT]),
        call(7, "submit_grok_alerts", alerts=[dict(ALERT, title="Yields rise", url="https://www.bls.gov/cpi/fixture")]),
        call(8, "submit_grok_alerts", alerts=[dict(ALERT, url="http://127.0.0.1:8000/private")]),
        call(9, "submit_grok_alerts", alerts=[dict(ALERT, source_type="official")]),
        call(10, "get_system_health", include_history="yes"), call(11, "get_latest_research_digest", limit=6),
        call(12, "get_system_health", path="/tmp"), call(13, "shell"), call(14, "get_latest_research_digest"),
    ]
    proc = subprocess.run([sys.executable, "scripts/grok_bot_mcp.py"], text=True, capture_output=True, timeout=40,
                          input="".join(json.dumps(row) + "\n" for row in messages),
                          env={**os.environ, "DATABASE_URL": url, "FINANCE_AGENT_STORAGE_ROOT": str(root)})
    assert proc.returncode == 0, proc.stderr
    rows = [json.loads(line) for line in proc.stdout.splitlines()]
    assert [row["id"] for row in rows] == list(range(1, 15))
    assert rows[0]["result"]["protocolVersion"] == version
    assert {t["name"] for t in rows[1]["result"]["tools"]} == {
        "get_system_health", "get_latest_research_digest", "submit_grok_alerts"}
    assert rows[2]["result"] == {} and body(rows[3])["status"] == "unavailable"
    assert [body(row)["inserted"] for row in rows[4:8]] == [1, 0, 0, 0]
    assert body(rows[4])["status"] == "success" and body(rows[5])["skipped"] == 1
    assert body(rows[6])["pending_translations"] == 1
    assert body(rows[7])["status"] == "failed" and rows[7]["result"]["isError"]
    assert all(row["error"]["code"] == -32602 for row in rows[8:13])
    assert body(rows[13])["status"] == "unavailable"
    assert str(tmp_path) not in proc.stdout
    with Session(create_engine(url)) as db:
        assert db.scalar(select(func.count()).select_from(NewsItemFact)) == 1
        fact = db.scalar(select(NewsItemFact))
        assert (fact.source_key, fact.source_type, fact.verification_status) == ("grok_bot", "supplemental", "single_source")
        [pending] = list_pending_grok_translations(db, limit=5)
        assert pending["url"].startswith("https://www.bls.gov/")


def test_health_and_digest_redaction(tmp_path, monkeypatch):
    from apps.api.services import report_index_service

    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("PRIVATE_TOKEN", "fixture-private-value")
    monkeypatch.setenv("DB_PASS", "fixture-short-pass")
    monkeypatch.setenv("REDIS_URL", "redis://:redispass@127.0.0.1:6379/0")
    path = tmp_path / "monitoring/system_monitor/latest.json"
    path.parent.mkdir(parents=True)
    exposure = "api_key=secret123 /srv/private/data C:\\secret\\x.csv fixture-private-value"
    cjk_exposure = (
        "文件位于/home/example/local/finance-agent/app/storage/secret.json请检查 "
        "读取storage/outputs/report.md失败 "
        "输出在outputs/2026-11-26/run-123目录 "
        "路径C:\\Users\\admin\\secret.txt失败 "
        "密钥sk-abcdef123456已过期 "
        "认证api_key=mysecret123无效 "
        "路径:configs/runtime.env报错 "
        "凭据fixture-short-pass及redis://:redispass@127.0.0.1:6379/0泄漏"
    )
    layer = {"status": "warn", "checks": [{"name": "test", "reason": exposure, "password": "nested-secret"}]}
    report = {"status": "warn", "layers": dict.fromkeys(["infrastructure", "scheduler", "data"], layer),
              "affected_modules": ["strategy/intraday"], "raw_path": str(tmp_path)}
    path.write_text(json.dumps(report))
    path.with_name("history.jsonl").write_text(json.dumps({"status": "warn", "private": exposure}) + "\n")
    server = Server()
    server.handle(msg(1, "initialize", protocolVersion="2025-03-26"))
    health = body(server.handle(call(2, "get_system_health", include_history=True)))
    assert health["status"] == "warn" and health["warehouse_freshness"]["status"] == "unavailable"
    assert health["history"] == [{"status": "warn"}]
    assert health["affected_modules"] == ["strategy/intraday"]
    assert "[redacted]" in str(health)
    monkeypatch.setattr(report_index_service, "list_reports_index", lambda *, limit, report_type: {"reports": [
        {"report_id": "research-1", "quality_status": "blocked", "publish_allowed": False,
         "title": "XAU/USD Call/Put 2026/11/26",
         "summary": f"{exposure} {cjk_exposure} storage/outputs/report.md configs/runtime.env dir/sub/x.csv ../secret.txt "
                    "XAU/USD y/y m/m Call/Put 2026/11/26 4000/3400",
         "generated_at": "2026-11-25T01:00:00Z"}
    ]})
    digest = body(server.handle(call(3, "get_latest_research_digest", limit=1)))
    assert digest["reports"][0]["quality_status"] == "blocked"
    assert digest["reports"][0]["publish_allowed"] is False
    summary = digest["reports"][0]["summary"]
    for preserved in ["XAU/USD", "y/y", "m/m", "Call/Put", "2026/11/26", "4000/3400", "报错", "请检查", "目录"]:
        assert preserved in summary
    assert digest["reports"][0]["title"] == "XAU/USD Call/Put 2026/11/26"
    for sensitive in ["secret123", "/srv", "x.csv", "fixture-private-value", "fixture-short-pass", "redispass",
                      "nested-secret", "/home/example", "secret.json", "storage/outputs", "outputs/2026-11-26",
                      "Users", "sk-abcdef123456", "mysecret123", "configs/runtime.env", "secret.txt", str(tmp_path)]:
        assert sensitive not in str([health, digest])


def test_digest_uses_registered_report_and_preserves_publication_decision(tmp_path, monkeypatch):
    from apps.api.services import _storage
    from database.models.report import ReportArtifact, ReportItem

    url = f"sqlite:///{tmp_path / 'digest.db'}"
    run_database_migrations(url)
    engine = create_engine(url)
    monkeypatch.setattr(_storage, "_PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(_storage, "_try_db_session", lambda: Session(engine))
    with Session(engine) as db:
        db.add(ReportItem(report_id="options-1", family="options", report_type="options_report", asset="XAUUSD",
                          title="期权研究摘要", report_metadata={"publish_allowed": False, "review_status": "pending",
                                                           "summary": "本期缺少独立确认。"}))
        db.add(ReportArtifact(artifact_id="options-art", report_id="options-1", artifact_type="analysis_md",
                              file_path="storage/outputs/options/report.md"))
        db.commit()
    server = Server()
    server.handle(msg(1, "initialize", protocolVersion="2024-11-05"))
    result = body(server.handle(call(2, "get_latest_research_digest", limit=1)))
    assert result["status"] == "available"
    row = result["reports"][0]
    assert row["report_id"] == "options-1" and row["generated_at"]
    assert row["summary"] == "本期缺少独立确认。"
    assert row["publish_allowed"] is False and row["quality_status"] == "pending"


def test_submit_grok_alerts_content_kind_and_legacy_digest_signature(tmp_path, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    from apps.api.services import report_index_service
    from apps.runtime import task_recorder
    from database.models.warehouse_news import NewsItemContext

    root = tmp_path / "store"
    url = f"sqlite:///{tmp_path / 'mcp-kind.sqlite'}"
    run_database_migrations(url)
    engine = create_engine(url)
    monkeypatch.setattr(task_recorder, "SessionLocal", sessionmaker(engine))
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(root))

    server = Server()
    server.handle(msg(1, "initialize", protocolVersion="2025-03-26"))

    # 非法 content_kind 被 strict schema 拦截返回 -32602
    invalid = server.handle(call(2, "submit_grok_alerts", alerts=[{**ALERT, "content_kind": "rumor"}]))
    assert invalid["error"]["code"] == -32602

    # institutional_view 合法提交并落库到 candidate_scope
    accepted = body(server.handle(call(
        3,
        "submit_grok_alerts",
        alerts=[{**ALERT, "url": "https://example.org/views/ubs", "content_kind": "institutional_view"}],
    )))
    assert accepted["status"] == "success" and accepted["inserted"] == 1
    with Session(engine) as db:
        scope = db.scalar(select(NewsItemContext.candidate_scope))
        assert scope == "institutional_view"

    # 兼容仅支持 asset 参数的旧版 list_reports_index 签名（如 runtime 4f85bf7）
    def legacy_list_reports_index(asset: str = "XAUUSD"):
        assert asset == "XAUUSD"
        return {
            "reports": [
                {"report_id": "ignored", "type": "strategy_card", "title": "ignored"},
                {"report_id": "r-1", "type": "gold_macro_daily", "title": "黄金日报 1",
                 "generated_at": "2026-11-26T00:00:00Z", "publish_allowed": True, "quality_status": "passed",
                 "summary": "摘要一"},
                {"report_id": "r-2", "type": "options_report", "title": "期权报告 2",
                 "generated_at": "2026-11-25T00:00:00Z", "publish_allowed": False, "review_status": "blocked",
                 "summary": "摘要二"},
            ]
        }

    monkeypatch.setattr(report_index_service, "list_reports_index", legacy_list_reports_index)
    digest = body(server.handle(call(4, "get_latest_research_digest", limit=1)))
    assert digest["status"] == "available"
    assert [row["report_id"] for row in digest["reports"]] == ["r-1"]
    assert digest["reports"][0]["quality_status"] == "passed"
    assert digest["reports"][0]["publish_allowed"] is True
    engine.dispose()
