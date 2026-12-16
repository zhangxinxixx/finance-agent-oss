"""Dated operating evidence for the local gold workbench. Only the monitor writes snapshots."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from apps.analysis.options.settlement_publication import read_settlement_metrics
from apps.api.services.gold_flash_service import get_gold_flash
from apps.collectors.cme.downloader import DEFAULT_SECTION_FILE, build_daily_bulletin_url
from apps.features.options.verified_open_interest import verified_open_interest
from apps.governance.artifact_io import update_json_atomically
from apps.monitoring.system_health import _systemctl, read_snapshot, storage_directory
from apps.output.gold_session_research import verified_period_bundle
from database.models.cme_results import CmeResultVersion
from database.models.cme import CmeParseRun, CmeRawFile
from database.models.cme_evidence import CmeParseEvidence, CmeSelectedEvidenceBinding, CmeSourceSelectionGuard, CmeTotalCheck
from database.models.raw_source import RawSourceFile, RawSourceLoad
from database.models.intraday_plan import IntradayOpportunity, IntradayPlanBatch, IntradaySimulatedPosition
from database.models.report import ReportItem
from database.models.task import TaskRun

BEIJING = ZoneInfo("Asia/Shanghai")
SCHEMA = "daily_operations.v1"
CATALOG = (
    ("morning", "早盘宏观报告", "报告", "工作日 08:30 盘前任务", "/reports"),
    ("noon", "黄金宏观早报", "报告", "工作日 10:00，含纽约收盘复盘", "/reports?types=gold_macro_daily"),
    ("weekly", "黄金宏观周报", "报告", "周日 12:10，午间新闻更新后", "/reports?types=gold_macro_weekly"),
    ("evening", "晚间黄金日结", "报告", "工作日 20:00 起", "/reports"),
    ("composite", "黄金综合研判", "报告", "盘前分析与质量复核后", "/reports"),
    ("premarket", "盘前采集与分析", "分析", "工作日 08:30", "/scheduler"),
    ("market", "黄金行情采集", "采集", "交易时段，按现有行情定时器", "/market-monitor"),
    ("macro", "宏观数据采集", "采集", "按各指标官方发布窗口", "/data-ingestion"),
    ("bulletin", "CME 黄金期权公报", "期权", "芝加哥初版、终版窗口", "/cme-options"),
    ("options", "期权分析与质量", "期权", "公报入库后，按分析批次", "/cme-options"),
    ("options_report", "期权研究报告", "期权", "按期权研究批次", "/reports"),
    ("news", "新闻采集", "快讯", "每 4 小时", "/event-flow?tab=live"),
    ("flash", "黄金快讯", "快讯", "新闻批次生成后", "/event-flow?tab=live"),
    ("strategy", "日内策略", "策略", "四个计划时段及条件复核", "/strategy"),
    ("paper", "模拟成交与复盘", "策略", "收盘巡检", "/strategy"),
)


def _at(stamp):
    if isinstance(stamp, str):
        stamp = datetime.fromisoformat(stamp)
    return stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)


def _empty_rows():
    return {key: dict(id=key, label=label, group=group, cadence=cadence, href=href, status="unknown",
                      detail="本次未取得该项证据。", schedule=None, run_state=None, run_id=None, evidence_id=None, observed_at=None)
            for key, label, group, cadence, href in CATALOG}


def _timer_schedule(probe):
    if probe.get("reason") in {"inactive_timer", "timer_not_scheduled"}:
        return "STOPPED"
    if probe.get("last_trigger") or probe.get("reason") == "waiting_first_trigger":
        return "RUNNING"
    return "UNKNOWN"


def close_schedule_state(health, *, systemctl=_systemctl):
    scanner = next((c for c in health["layers"]["infrastructure"]["checks"]
                    if c["name"] == "report-window-scanner.timer"), {})
    state = _timer_schedule(scanner)
    if state == "RUNNING":
        return "RUNNING"
    try:
        units = systemctl("list-units", "--type=timer", "--state=active", "--no-legend", "--plain",
                          "finance-agent-gold-daily-close@*.timer")
    except (OSError, subprocess.SubprocessError):
        return "UNKNOWN"
    day = _at(health["checked_at"]).astimezone(BEIJING).date()
    for line in units.splitlines():
        name = line.split()[0] if line.split() else ""
        since = name.removeprefix("finance-agent-gold-daily-close@").removesuffix(".timer")
        try:
            if date.fromisoformat(since) <= day:
                return "RUNNING"
        except ValueError:
            continue
    return state


def _set(row, status, detail, *, stamp=None, identity=None):
    row.update(status=status, detail=detail, observed_at=_at(stamp).isoformat() if stamp else None,
               evidence_id=str(identity) if identity is not None else None)


def _not_delivered(row, local, due, *, weekdays=True):
    if weekdays and local.weekday() >= 5:
        _set(row, "not_due", "周末无常规交付窗口。")
    elif row["schedule"] == "STOPPED":
        _set(row, "disabled", "调度已停用，当日没有匹配的交付。")
    elif local.time() < due:
        _set(row, "not_due", "尚未到当日预定开始时间。")
    elif row["run_state"] in {"pending", "running"}:
        _set(row, "running", "已登记任务，等待产物。")
    elif row["run_state"] in {"failed", "blocked", "cancelled"}:
        _set(row, "blocked", "关联批次未成功，尚无该批产物。")
    else:
        _set(row, "missing", "已到预定开始时间，尚无匹配的当日交付。")


def _record_task(row, task):
    if not task:
        return
    state = task.status.value
    status = {"success": "ready", "partial_success": "partial", "degraded": "partial",
              "pending": "running", "running": "running", "blocked": "blocked", "failed": "failed"}.get(state, "unknown")
    detail = {"success": "任务账本已登记成功。", "partial_success": "任务部分成功，部分输入或步骤未完成。",
              "pending": "任务正在排队。", "running": "任务正在执行。"}.get(state, "按运行号核查任务与步骤记录。")
    error = (task.error_summary or "").lower()
    if "cme" in error and ("timed_out" in error or "timed out" in error or "timeout" in error):
        detail = "CME 公报下载超时，盘前整批失败。"
    elif error == "research_generation_failed":
        detail = "综合研究正文生成失败，请按运行号核对模型调用记录。"
    row.update(run_state=state, run_id=str(task.id))
    # created_at is the timezone-aware registration clock, including on older
    # PostgreSQL installations where started_at and ended_at have no offset.
    _set(row, status, detail, stamp=task.created_at, identity=task.id)


def _registry(rows, db, root, local, now):
    day = local.date()
    start = datetime.combine(day, time.min, BEIJING)
    kinds = ("premarket", "gold_macro_daily_noon", "news_refresh")
    tasks = db.scalars(select(TaskRun).where(TaskRun.task_type.in_(kinds), TaskRun.created_at <= now,
                       ((TaskRun.task_type == "news_refresh") & (TaskRun.created_at >= start)) |
                       ((TaskRun.task_type != "news_refresh") & (TaskRun.trade_date == day.isoformat())))
                       .order_by(TaskRun.created_at, TaskRun.id))
    latest = {t.task_type: t for t in tasks}
    for key, kind, due in (("premarket", "premarket", time(8, 30)), ("news", "news_refresh", time.min)):
        _not_delivered(rows[key], local, due, weekdays=key != "news")
        _record_task(rows[key], latest.get(kind))
    specs = (("morning", "macro_report", "premarket", time(8, 30)),
             ("noon", "gold_macro_daily_markdown", "gold_macro_daily_noon", time(10)),
             ("evening", "gold_policy_daily_report", None, time(20)),
             ("composite", "final_report_markdown", "premarket", time(8, 30)),
             ("options_report", "cme_options_research_markdown", None, None))
    records = list(db.scalars(select(ReportItem).options(selectinload(ReportItem.artifacts)).where(
        ReportItem.asset == "XAUUSD", ReportItem.trade_date == day, ReportItem.created_at <= now,
        ReportItem.family.in_([s[1] for s in specs])).order_by(ReportItem.created_at.desc(), ReportItem.report_id)))
    for key, family, kind, due in specs:
        row = rows[key]
        task = latest.get(kind)
        if key == "noon":
            record = next((r for r in records if r.family == family and task and r.report_id == task.final_result_id
                           and (r.report_metadata or {}).get("delivery_mode") in {"scheduled_morning", "scheduled_noon"}), None)
        elif key == "options_report" and rows["bulletin"].get("source_date"):
            bulletin = rows["bulletin"]
            versions = db.scalars(select(ReportItem).options(selectinload(ReportItem.artifacts)).where(
                ReportItem.asset == "XAUUSD", ReportItem.family == family,
                ReportItem.trade_date == date.fromisoformat(bulletin["source_date"]), ReportItem.created_at <= now)
                .order_by(ReportItem.created_at.desc(), ReportItem.report_id))
            record = next((r for r in versions if (r.report_metadata or {}).get("input_snapshot_ids", {}).get("PG64")
                           == bulletin["evidence_id"] and (r.report_metadata or {}).get("source_status")
                           == bulletin["edition"]), None)
        else:
            record = next((r for r in records if r.family == family and
                           (kind is None or (task is not None and r.run_id == str(task.id)))), None)
        if task:
            row.update(run_state=task.status.value, run_id=str(task.id))
        if record is None:
            if due is None:
                _set(row, "no_output", "登记库中尚无归属今日的期权研究报告。")
            else:
                _not_delivered(row, local, due)
            if key == "evening" and row["status"] == "missing":
                from apps.runtime.premarket_snapshot_authority import resolve_gold_daily_report_premarket_snapshot
                authority = resolve_gold_daily_report_premarket_snapshot(db, storage_root=root, trade_date=day.isoformat())
                if authority.status != "found":
                    row["reason_code"] = authority.reason_code
                    _set(row, "unknown" if authority.status == "unavailable" else "blocked",
                         "当日盘前快照尚未通过正式输入校验，晚报无法据此生成。")
            if task:
                row.update(evidence_id=str(task.id), observed_at=_at(task.created_at).isoformat())
            continue
        primary = [a for a in record.artifacts if a.is_primary and a.status == "generated" and a.sha256]
        valid = False
        content = b""
        if len(primary) == 1:
            path = (root / primary[0].file_path).resolve()
            try:
                if path.is_relative_to(root.resolve()) and path.is_file():
                    content = path.read_bytes()
                    valid = sha256(content).hexdigest() == primary[0].sha256
            except OSError:
                _set(row, "unknown", "主报告文件暂时无法读取。", stamp=record.created_at, identity=record.report_id)
                continue
        if not valid:
            _set(row, "blocked", "有报告登记，主文件缺失或摘要校验失败。", stamp=record.created_at, identity=record.report_id)
            continue
        publication = (record.report_metadata or {}).get("publication_status")
        qualified = record.data_status == "live" and record.lifecycle_status in {"generated", "snapshot_bound", "published"}
        if key == "evening":
            qualified = qualified and publication == "accepted" and record.lifecycle_status == "snapshot_bound"
        detail = "报告已生成，可打开全文。" if qualified else "研究稿已生成，正式发布待核。"
        if key == "noon":
            metadata = record.report_metadata or {}
            qualified = (task.status.value == "success" and metadata.get("generation_status") == "success"
                         and metadata.get("review_status") == "pass" and metadata.get("quality_eligible") is True)
            detail = "宏观日报已生成并通过模型复核，可阅读全文。" if qualified else "宏观研究稿已登记，等待复核。"
        if key == "options_report":
            detail = f"{record.title}，可打开研究正文和同版依据。"
        if key == "morning":
            lines = content.decode("utf-8", errors="replace").splitlines()
            heading = next((i for i, line in enumerate(lines) if line.strip() == "## 核心结论"), None)
            if heading is not None:
                first = next((line.strip() for line in lines[heading + 1:] if line.strip()), "")
                if first and not first.startswith(("#", "|")):
                    detail = first if len(first) <= 150 else first[:149] + "…"
        _set(row, "ready" if qualified else "partial", detail, stamp=record.created_at, identity=record.report_id)
        row["href"] = "/reports/" + quote(record.report_id, safe="")


def _weekly(row, db, root, local, now):
    """The Sunday delivery belongs to Friday's trading session."""
    if local.weekday() != 6:
        _set(row, "not_due", "周日午间新闻更新后生成。")
        return
    friday = local.date() - timedelta(days=2)
    task = db.scalar(select(TaskRun).where(
        TaskRun.task_type == "gold_macro_weekly", TaskRun.trade_date == friday.isoformat(),
        TaskRun.created_at <= now,
    ).order_by(TaskRun.created_at.desc()).limit(1))
    if task:
        row.update(run_id=str(task.id), run_state=task.status.value)
    if not task or task.status.value != "success":
        _not_delivered(row, local, time(12, 10), weekdays=False)
        return
    report = db.get(ReportItem, f"gold_macro_weekly:{task.id}")
    if (not report or report.trade_date != friday or report.snapshot_id != task.snapshot_id
            or _at(report.created_at) > now or _at(report.updated_at) > now
            or report.report_metadata.get("historical_replay") is not False
            or not verified_period_bundle(report, report.artifacts, root.resolve())):
        _set(row, "blocked", "本周研究稿与登记文件未能核对，暂缓接续。")
        return
    _set(row, "ready", f"已归档截至 {friday} 收盘的周报，供周一早报复核。",
         stamp=report.created_at, identity=report.report_id)
    row["href"] = "/reports/" + quote(report.report_id, safe="")


def _warehouse(rows, root, now, max_minutes):
    snapshot = read_snapshot(root, "warehouse_freshness")
    checked = _at(snapshot["checked_at"])
    if not 0 <= (now - checked).total_seconds() <= max_minutes * 60:
        for key in ("market", "macro"):
            _set(rows[key], "stale", "数仓巡检快照已超出时效或时间异常。", stamp=checked)
        return
    for key, prefixes in (("market", ("twelvedata_xauusd:",)), ("macro", ("fred:", "treasury"))):
        items = [i for i in snapshot["items"] if i["source"].startswith(prefixes)]
        if not items:
            reason = "数仓巡检未返回该组的业务时点，无法核定新鲜度。"
            if snapshot.get("status") == "unavailable" and "OperationalError" in str(snapshot.get("reason")):
                reason = "本次数仓 PostgreSQL 只读查询失败，数据时效待核实。"
            _set(rows[key], "unknown", reason, stamp=checked)
            continue
        bad = [i for i in items if i["status"] not in {"fresh", "not_due"}]
        status = "ready" if not bad else "failed" if all(i["status"] == "failed" for i in items) else "partial"
        detail = f"本期 {len(items)} 项，{len(items) - len(bad)} 项符合应到窗口。"
        if bad:
            detail += " 待核：" + "、".join(i.get("label") or i["source"] for i in bad) + "。"
            rows[key]["diagnostic"] = "；".join(f"{i.get('label') or i['source']} · {i.get('reason') or i['status']}" for i in bad)
        _set(rows[key], status, detail, stamp=checked, identity=", ".join(i["source"] for i in items))


def _bulletin(row, db, root, local, now):
    start = datetime.combine(local.date(), time.min, BEIJING)
    proof = db.execute(select(CmeRawFile.report_date, CmeParseRun.status, RawSourceFile.sha256,
        RawSourceLoad.loaded_records, RawSourceLoad.completed_at).select_from(RawSourceFile)
        .join(RawSourceLoad, RawSourceLoad.raw_file_id == RawSourceFile.id)
        .join(CmeRawFile, CmeRawFile.sha256 == RawSourceFile.sha256)
        .join(CmeParseRun, CmeParseRun.raw_file_id == CmeRawFile.id).where(
            RawSourceFile.storage_root == str(root.resolve()), RawSourceFile.source_key == "cme_daily_bulletin",
            RawSourceFile.source_url == build_daily_bulletin_url(), CmeRawFile.section == Path(DEFAULT_SECTION_FILE).stem,
            RawSourceFile.state == "loaded", RawSourceFile.collected_at.between(start, now),
            RawSourceLoad.status == "completed", RawSourceLoad.dataset == "cme-options",
            RawSourceLoad.expected_records == RawSourceLoad.loaded_records, RawSourceLoad.loaded_records > 0,
            RawSourceLoad.rejected_records == 0, RawSourceLoad.completed_at <= now)
        .order_by(RawSourceFile.collected_at.desc(), RawSourceLoad.completed_at.desc()).limit(1)).first()
    if proof is None:
        _set(row, "no_output", "今日未找到采集时间、官方来源和入库数量均可核对的 PG64 回执。")
        return
    trade_day, phase, digest, count, stamp = proof
    row.update(source_date=trade_day, edition=phase)
    phase_label = {"FINAL": "终版", "PRELIMINARY": "初版"}.get(phase, phase)
    _set(row, "ready" if phase in {"FINAL", "PRELIMINARY"} else "partial",
         f"公报交易日 {trade_day}，{phase_label}，{count:,} 条明细已有完整入库回执。",
         stamp=stamp, identity=digest)


def _options(row, db, local, now, bulletin):
    # Result date belongs to the bulletin; persisted_at is the operating-day clock.
    stmt = select(CmeResultVersion).where(
        CmeResultVersion.asset == "XAUUSD", CmeResultVersion.namespace == "cme",
        CmeResultVersion.product_code == "OG", CmeResultVersion.result_kind == "cme_options_structure",
        CmeResultVersion.persisted_at >= datetime.combine(local.date(), time.min, BEIJING),
        CmeResultVersion.persisted_at <= now)
    if bulletin.get("source_date"):
        day = date.fromisoformat(bulletin["source_date"])
        guard = db.get(CmeSourceSelectionGuard, ("OG", day))
        if guard and guard.updated_at and _at(guard.updated_at) <= now and guard.status == "blocked":
            reason = {"CME_TOTAL_UNKNOWN": "月度 TOTAL 核对证据不足",
                      "CME_TOTAL_MISMATCH": "月度 TOTAL 与明细汇总不符"}.get(guard.reason, "期权输入核验未通过")
            counts = db.execute(select(CmeTotalCheck.field_code, CmeTotalCheck.status, func.count())
                .select_from(CmeTotalCheck).join(CmeSelectedEvidenceBinding, CmeSelectedEvidenceBinding.id == CmeTotalCheck.binding_id)
                .join(CmeParseEvidence, CmeParseEvidence.id == CmeSelectedEvidenceBinding.evidence_id)
                .where(CmeSelectedEvidenceBinding.selected_receipt_id == guard.selected_receipt_id,
                       CmeSelectedEvidenceBinding.source_generation == guard.source_generation,
                       CmeParseEvidence.raw_sha256 == bulletin["evidence_id"], CmeParseEvidence.trade_date == day,
                       CmeParseEvidence.phase == bulletin["edition"], CmeParseEvidence.product_code == "OG",
                       CmeTotalCheck.created_at <= now)
                .group_by(CmeTotalCheck.field_code, CmeTotalCheck.status)).all()
            fields = {"globex_volume": "电子盘成交量", "outcry_volume": "场内成交量", "pnt_volume": "协商成交量",
                      "open_interest": "持仓量", "oi_change": "持仓变化"}
            pending = sorted({fields.get(field, "其他字段") for field, state, _ in counts if state != "pass"})
            breakdown = ""
            if pending:
                passed = sum(n for _, state, n in counts if state == "pass")
                breakdown = f"{passed}/{sum(n for _, _, n in counts)} 项通过；待核字段为{'、'.join(pending)}。"
            row["reason_code"] = guard.reason
            _set(row, "blocked", f"{day} 公报已入库。{reason}。{breakdown}本期结构尚不能用于策略。",
                 stamp=guard.updated_at, identity=guard.selected_fingerprint)
            return
        stmt = stmt.where(CmeResultVersion.trade_date == day, CmeResultVersion.source_phase == bulletin["edition"])
    entry = db.scalar(stmt.order_by(CmeResultVersion.persisted_at.desc(), CmeResultVersion.id).limit(1))
    if entry is None:
        _set(row, "no_output", "今天尚无新入库的 OG 期权结构结果。公报采集另列。")
        return
    passed = entry.quality_status == "pass" and entry.status == "available"
    quality = {"pass": "质量核验通过", "fail": "质量核验失败", "unknown": "缺少完整质量证据"}.get(entry.quality_status, "质量状态待复核")
    _set(row, "ready" if passed else "partial",
         f"公报交易日 {entry.trade_date}，已保存结构结果，{quality}。",
         stamp=entry.persisted_at, identity=entry.id)


def _flash(row, root, local, now):
    value = get_gold_flash(root=root, now=now)
    stamp = value.get("as_of")
    if not stamp or _at(stamp).astimezone(BEIJING).date() != local.date():
        _set(row, "no_output", "今天尚无新的快讯快照。")
        return
    count = len(value["items"])
    state = {"available": "ready", "empty": "idle", "partial": "partial", "stale": "stale"}.get(value["status"], "unknown")
    editor = {"ok": "编辑已完成", "available": "编辑已完成", "unavailable": "编辑服务暂不可用",
              "disabled": "使用规则整理"}.get(value["editor_status"], "编辑状态待核对")
    _set(row, state, f"本批近 24 小时可展示 {count} 条快讯。",
         stamp=stamp, identity=value["run_id"])
    if value.get("last_attempt"):
        row["detail"] = f"近 24 小时可读 {count} 条，来自北京时间 {_at(stamp).astimezone(BEIJING):%H:%M} 的已编译批次。"
        editor = f"最新编辑尝试于 {value['last_attempt']['as_of']} 完成，未取得新编译结果。"
    row["diagnostic"] = editor


def _news_collection(row, root, local, now):
    if row["run_state"] in {"running", "pending"}:
        return
    start = datetime.combine(local.date(), time.min, BEIJING).astimezone(UTC)
    newest = None
    # Existing pre-cutover batches may live under the UTC date of local midnight.
    for day in {start.date(), local.date()}:
        for path in (root / "features/news" / day.isoformat()).glob("*/collection_diagnostics.json"):
            receipt = json.loads(path.read_bytes())
            stamp = (receipt.get("news_freshness") or {}).get("as_of")
            if not stamp or receipt.get("run_id") != path.parent.name or receipt.get("retrieved_date") != day.isoformat():
                continue
            observed = _at(stamp)
            if start <= observed <= now and (newest is None or observed > newest[0]):
                newest = observed, receipt
    if newest is None:
        return
    observed, receipt = newest
    if row["observed_at"] and _at(row["observed_at"]) > observed:
        return
    sources = receipt["latest_collector_status_by_collector"]
    counts = []
    for key, name in (("reuters_public_news", "路透"), ("google_news_rss", "Google 新闻"), ("gdelt_news", "GDELT")):
        source = sources.get(key) or {}
        total, added = source.get("collected_items"), source.get("new_items")
        if source.get("status") in {"success", "partial"} and type(total) is int and type(added) is int:
            counts.append(f"{name}收录 {total} 条（新增 {added} 条）")
    if not counts and not any(key in sources for key in ("reuters_public_news", "google_news_rss", "gdelt_news")):
        return
    complete = bool(counts) and all(source.get("status") == "success" for source in sources.values())
    summary = "，".join(counts) + "。" if counts else "本批未取得可核实的新闻条数。"
    _set(row, "ready" if complete else "partial", summary, stamp=observed, identity=receipt["run_id"])
    if row["run_id"] != receipt["run_id"]:
        row.update(run_id=receipt["run_id"], run_state=None)


def _ledger(rows, db, local, now):
    day = local.date()
    batches = list(db.scalars(select(IntradayPlanBatch).where(IntradayPlanBatch.asset == "XAUUSD",
                   IntradayPlanBatch.strategy_day == day, IntradayPlanBatch.as_of <= now).order_by(IntradayPlanBatch.as_of)))
    if not batches:
        _not_delivered(rows["strategy"], local, time(8, 30))
        _set(rows["paper"], "no_output", "该策略日尚无冻结批次。")
        return
    batch = batches[-1]
    slot = {"ASIA_OPEN": "亚洲早盘", "EUROPE_PRE": "欧盘前", "NY_PRE": "纽约盘前", "NY_MORNING_REVIEW": "纽约上午复核",
            "EVENT_PRE_WARNING": "数据发布前预警", "EVENT_POST_EVAL": "数据发布后评估"}.get(batch.slot_code, "临时复核")
    _set(rows["strategy"], "ready", f"策略日 {day} 已冻结 {len(batches)} 批，最近时段为{slot}。",
         stamp=batch.as_of, identity=batch.batch_id)
    opps = db.scalar(select(func.count()).select_from(IntradayOpportunity).where(
        IntradayOpportunity.asset == "XAUUSD", IntradayOpportunity.strategy_day == day, IntradayOpportunity.created_at <= now))
    positions = db.scalar(select(func.count()).select_from(IntradaySimulatedPosition).where(
        IntradaySimulatedPosition.asset == "XAUUSD", IntradaySimulatedPosition.strategy_day == day,
        IntradaySimulatedPosition.opened_at <= now))
    _set(rows["paper"], "ready" if positions else "idle", f"{opps} 个候选，{positions} 笔模拟成交。",
         stamp=now, identity=f"XAUUSD/{day}")


def build_daily_operations(db, root: Path, health: dict, *, close_timer: str | None, warehouse_max_minutes=60):
    now = _at(health["checked_at"])
    local = now.astimezone(BEIJING)
    rows = _empty_rows()
    scheduler = health["layers"]["scheduler"]["checks"]
    schedules = next((c["schedules"] for c in scheduler if c["name"] == "schedule_inventory"), {})
    for key, name in (("morning", "premarket_daily"), ("composite", "premarket_daily"), ("premarket", "premarket_daily"),
                      ("noon", "gold_macro_daily_weekday_noon"), ("news", "news_refresh_4h"), ("flash", "news_refresh_4h")):
        rows[key]["schedule"] = schedules.get(name, "UNKNOWN")
    rows["evening"]["schedule"] = close_timer
    rows["weekly"]["schedule"] = schedules.get("gold_macro_weekly_sunday", "UNKNOWN")
    infra = {c["name"]: c for c in health["layers"]["infrastructure"]["checks"]}
    for key, unit in (("market", "finance-agent-market-refresh.timer"), ("paper", "finance-agent-market-refresh.timer"),
                      ("bulletin", "finance-agent-cme-refresh.timer")):
        rows[key]["schedule"] = _timer_schedule(infra.get(unit, {}))
    for keys, probe in (
        (("bulletin",), lambda: _bulletin(rows["bulletin"], db, root, local, now)),
        (("weekly",), lambda: _weekly(rows["weekly"], db, root, local, now)),
        (("morning", "noon", "evening", "composite", "options_report", "premarket", "news"),
         lambda: _registry(rows, db, root, local, now)),
        (("market", "macro"), lambda: _warehouse(rows, root, now, warehouse_max_minutes)),
        (("options",), lambda: _options(rows["options"], db, local, now, rows["bulletin"])),
        (("news",), lambda: _news_collection(rows["news"], root, local, now)),
        (("flash",), lambda: _flash(rows["flash"], root, local, now)),
        (("strategy", "paper"), lambda: _ledger(rows, db, local, now)),
    ):
        try:
            probe()
        except (SQLAlchemyError, OSError, ValueError, KeyError, TypeError) as exc:
            # Each source has its own receipt. Preserve independent results if
            # one store is offline, corrupt, or a required column is unavailable.
            if isinstance(exc, SQLAlchemyError):
                db.rollback()
            for key in keys:
                if rows[key]["status"] == "unknown":
                    _set(rows[key], "unknown", f"本项证据读取失败（{type(exc).__name__}）。")
    try:
        oi = verified_open_interest(db, now)
    except (SQLAlchemyError, OSError, ValueError):
        oi = None
    if oi:
        row = rows["options"]
        same_bulletin = (rows["bulletin"].get("source_date") == oi["trade_date"]
                         and rows["bulletin"]["evidence_id"] == oi["source_sha256"])
        if same_bulletin:
            row["diagnostic"] = row["detail"]
            if row["status"] == "blocked":
                row["status"] = "partial"
            row["detail"] = (f"{oi['trade_date']} 总持仓 {oi['open_interest']:,} 张（{oi['oi_change']:+,}）。"
                             f"看涨 {oi['sides']['CALL']['open_interest']:,} 张，看跌 {oi['sides']['PUT']['open_interest']:,} 张。")
        try:
            settlement = read_settlement_metrics(root, oi, now)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            settlement = None
            row["diagnostic"] = f"{row.get('diagnostic') or row['detail']} 结算研究快照校验失败（{type(exc).__name__}）。"
        if settlement:
            oi["settlement"] = settlement
            for concentration in oi["concentrations"]:
                month = next((m for m in settlement["months"] if m["expiry"] == concentration["expiry"]
                              and m["open_interest"] == concentration["open_interest"]), None)
                if month:
                    # The paired reader reconciles the unfiltered Call and Put inventories.
                    concentration["peaks"] = [dict(side=p["option_type"], strike=p["strike"],
                        open_interest=p["open_interest"], oi_change=p["oi_change"]) for p in month["peaks"]]
            value = settlement["net_gex"]
            if same_bulletin and value is not None:
                row["detail"] += f" 近两月净 GEX {value / 1e8:+.2f} 亿美元 / GC 变动 1%。"
        if same_bulletin and rows["options_report"]["status"] == "ready":
            oi["report_id"] = rows["options_report"]["evidence_id"]
    outcomes = {"premarket": "盘前整批尚未完成。", "evening": "当日晚间日结尚未交付。",
                "composite": "当日正式综合研判尚未交付。", "market": "本次未确认行情最新覆盖时点。",
                "macro": "本次未确认宏观数据最新覆盖期。", "options": "本期尚无完整的期权结构结论。"}
    for key, outcome in outcomes.items():
        row = rows[key]
        if row["status"] in {"failed", "blocked", "unknown", "stale"}:
            row["diagnostic"], row["detail"] = row["detail"], outcome
    return {"schema_version": SCHEMA, "day": local.date().isoformat(), "timezone": "Asia/Shanghai",
            "checked_at": now.isoformat(), "cme_open_interest": oi, "items": list(rows.values())}


def persist_daily_operations(root, snapshot):
    day = date.fromisoformat(snapshot["day"])
    path = storage_directory(root) / "monitoring" / "daily_operations" / f"{day}.json"
    return update_json_atomically(path, lambda prior: prior if prior and _at(prior["checked_at"]) > _at(snapshot["checked_at"])
                                  else snapshot)


def read_daily_operations(root, day: date, now=None):
    path = storage_directory(root) / "monitoring" / "daily_operations" / f"{day}.json"
    doc = json.loads(path.read_bytes())
    if (not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA or doc.get("day") != day.isoformat()
            or not isinstance(doc.get("items"), list) or _at(doc["checked_at"]).astimezone(BEIJING).date() != day):
        raise ValueError("invalid daily operations snapshot")
    if any(not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in
           ("id", "label", "group", "cadence", "status", "detail", "href")) for row in doc["items"]):
        raise ValueError("invalid daily operations rows")
    clock = now or datetime.now(UTC)
    age = (clock - _at(doc["checked_at"])).total_seconds()
    if age < 0:
        raise ValueError("future daily operations snapshot")
    observation = "archived" if day < clock.astimezone(BEIJING).date() else "stale" if age > 7200 else "current"
    return {**doc, "observation": observation}
