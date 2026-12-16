"""Read existing Jin10 and market-odds artifacts for the legacy market endpoints.

The report registry reader has a different contract (registered HTML/analysis).
Keep this reader's JSON, markdown and external weekly-report behavior unchanged.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class MarketReportReader:
    def __init__(self, project_root: Path):
        self.project_root = project_root

    def get_jin10_daily_report_latest(self) -> dict[str, Any] | None:
        base = self.project_root / "storage" / "outputs" / "jin10"
        if not base.exists():
            return None
        for date_dir in sorted((d for d in base.iterdir() if d.is_dir()), reverse=True):
            for run_dir in sorted((d for d in date_dir.iterdir() if d.is_dir()), reverse=True):
                result = self._load_jin10_daily_report(date_dir.name, run_dir.name)
                if result is None:
                    continue
                if not self._is_daily_storage_report(result):
                    continue
                result["report_type"] = "daily"
                return result
        return None

    def get_jin10_daily_report(self, date: str, run_id: str) -> dict[str, Any] | None:
        result = self._load_jin10_daily_report(date, run_id)
        if result is not None:
            if not self._is_daily_storage_report(result):
                return None
            result["report_type"] = "daily"
        return result

    def get_jin10_weekly_report_latest(self) -> dict[str, Any] | None:
        """查找最新周报：合并 storage/outputs/jin10 与 ~/jin10-reports 后按日期取最新。"""
        candidates: list[tuple[str, str, dict[str, Any]]] = []

        base = self.project_root / "storage" / "outputs" / "jin10"
        if base.exists():
            for date_dir in (d for d in base.iterdir() if d.is_dir()):
                for run_dir in (d for d in date_dir.iterdir() if d.is_dir()):
                    result = self._load_jin10_daily_report(date_dir.name, run_dir.name)
                    if result is None:
                        continue
                    if self._is_weekly_storage_report(result):
                        report_meta = self._load_jin10_report_meta(date_dir.name, run_dir.name)
                        weekly = self._merge_report_meta(result, report_meta) if report_meta else result
                        candidates.append((str(weekly.get("date") or date_dir.name), str(weekly.get("article_id") or weekly.get("run_id") or run_dir.name), weekly))

        external = Path("~/jin10-reports").expanduser()
        if external.exists():
            for date_dir in (d for d in external.iterdir() if d.is_dir()):
                for sub_dir in (d for d in date_dir.iterdir() if d.is_dir()):
                    for article_dir in (d for d in sub_dir.iterdir() if d.is_dir()):
                        meta = self._load_jin10_report_meta(date_dir.name, article_dir.name)
                        if meta and self._is_explicit_jin10_weekly(meta):
                            weekly = {
                                "article_id": meta.get("id"),
                                "run_id": article_dir.name,
                                "date": meta.get("date"),
                                "title": meta.get("title"),
                                "report_type": "weekly",
                                "category": meta.get("category"),
                                "source_url": meta.get("source_url"),
                                "image_count": self._jin10_weekly_image_count(meta, date_dir.name, article_dir.name),
                                "content": "",
                                "format": "markdown",
                            }
                            self._attach_jin10_weekly_markdown(weekly, date_dir.name, article_dir.name)
                            candidates.append((str(weekly.get("date") or date_dir.name), str(weekly.get("article_id") or article_dir.name), weekly))

        if not candidates:
            return None
        return sorted(candidates, key=lambda item: (item[0], item[1]), reverse=True)[0][2]

    def _merge_report_meta(self, result: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
        """将 meta.json 的字段合并到 storage 结果中，并用完整原稿覆盖 content。"""
        result["report_type"] = "weekly"
        for key in ("date", "title", "category", "source_url"):
            if meta.get(key) and not result.get(key):
                result[key] = meta.get(key)
        report_date = meta.get("date") or result.get("date") or ""
        article_id = meta.get("id") or result.get("article_id") or ""
        result["image_count"] = self._jin10_weekly_image_count(meta, str(report_date), str(article_id))
        # 替换 content 为原始 markdown 报告，优先使用 storage 解析后的完整原稿和本地图。
        self._attach_jin10_weekly_markdown(result, str(report_date), str(article_id))
        return result

    def _jin10_weekly_storage_base(self, date: str, article_id: str) -> Path:
        return self.project_root / "storage" / "outputs" / "jin10" / date / article_id

    def _read_jin10_storage_raw_markdown(self, date: str, article_id: str) -> str:
        path = self._jin10_weekly_storage_base(date, article_id) / "raw_article_report.md"
        if not path.exists():
            return ""
        try:
            return path.read_text(encoding="utf-8")
        except Exception:
            return ""

    def _jin10_storage_figure_count(self, date: str, article_id: str) -> int:
        figures = self._jin10_weekly_storage_base(date, article_id) / "figures"
        if not figures.exists():
            return 0
        return len([path for path in figures.glob("*.png") if path.is_file()])

    def _jin10_weekly_image_count(self, meta: dict[str, Any], date: str, article_id: str) -> int:
        storage_count = self._jin10_storage_figure_count(date, article_id)
        if storage_count:
            return storage_count
        images = meta.get("images")
        return len(images) if isinstance(images, list) else 0

    def _attach_jin10_weekly_markdown(self, payload: dict[str, Any], date: str, article_id: str) -> None:
        storage_md = self._read_jin10_storage_raw_markdown(date, article_id)
        if storage_md:
            payload["content"] = storage_md
            payload["format"] = "markdown"
            payload["path"] = str((self._jin10_weekly_storage_base(date, article_id) / "raw_article_report.md").relative_to(self.project_root))
            payload["asset_base_url"] = f"/api/jin10/report-bundle/{date}/{article_id}/asset/"
            return

        raw_md = self._read_jin10_report_content(date, article_id)
        if raw_md:
            payload["content"] = raw_md
            payload["format"] = "markdown"

    def _read_jin10_report_content(self, date: str, article_id: str) -> str:
        """读取报告 markdown 内容。"""
        candidates = [
            Path(f"~/jin10-reports/{date}/daily/{article_id}/report.md").expanduser(),
            Path(f"~/jin10-reports/{date}/weekly/{article_id}/report.md").expanduser(),
            Path(f"~/jin10-reports/{date}/金银报告/{article_id}/report.md").expanduser(),
            Path(f"~/jin10-reports/{date}/报告/{article_id}/report.md").expanduser(),
            Path(f"~/jin10-reports/{date}/黄金周报/{article_id}/report.md").expanduser(),
        ]
        for path in candidates:
            if path.exists():
                try:
                    return path.read_text(encoding="utf-8")
                except Exception:
                    return ""
        return ""

    def get_jin10_weekly_report(self, date: str, run_id: str) -> dict[str, Any] | None:
        """按日期和 run_id 查找周报"""
        result = self._load_jin10_daily_report(date, run_id)
        if result is not None:
            if self._is_weekly_storage_report(result):
                report_meta = self._load_jin10_report_meta(date, run_id)
                return self._merge_report_meta(result, report_meta) if report_meta else result
            return None
        # 查 ~/jin10-reports
        meta = self._load_jin10_report_meta(date, run_id)
        if meta and self._is_explicit_jin10_weekly(meta):
            weekly = {
                "article_id": meta.get("id"),
                "run_id": run_id,
                "date": meta.get("date"),
                "title": meta.get("title"),
                "report_type": "weekly",
                "category": meta.get("category"),
                "source_url": meta.get("source_url"),
                "image_count": self._jin10_weekly_image_count(meta, date, run_id),
                "content": "",
                "format": "markdown",
            }
            self._attach_jin10_weekly_markdown(weekly, date, run_id)
            return weekly
        return None

    def _load_jin10_report_meta(self, date: str, article_id: str) -> dict[str, Any] | None:
        """从 ~/jin10-reports 或 storage 中加载报告 meta.json，自动推断 report_type。"""
        candidates = [
            Path(f"~/jin10-reports/{date}/daily/{article_id}/meta.json").expanduser(),
            Path(f"~/jin10-reports/{date}/weekly/{article_id}/meta.json").expanduser(),
            Path(f"~/jin10-reports/{date}/金银报告/{article_id}/meta.json").expanduser(),
            Path(f"~/jin10-reports/{date}/报告/{article_id}/meta.json").expanduser(),
            Path(f"~/jin10-reports/{date}/黄金周报/{article_id}/meta.json").expanduser(),
        ]
        for path in candidates:
            if path.exists():
                try:
                    meta = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    return None
                # 推断 report_type（兼容旧 meta.json 无此字段）
                if "report_type" not in meta:
                    parent = path.parent.parent.name  # daily/weekly/金银报告/报告
                    meta["report_type"] = "weekly" if parent in ("weekly", "黄金周报") and self._is_explicit_jin10_weekly(meta) else "daily"
                return meta
        return None

    def _load_jin10_daily_report(self, date: str, run_id: str) -> dict[str, Any] | None:
        base = self.project_root / "storage" / "outputs" / "jin10" / date / run_id
        json_path = base / "daily_analysis.json"
        html_path = base / "daily_analysis.html"
        if not json_path.exists() or not html_path.exists():
            return None
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        raw_payload = self._read_optional_jin10_json(base / "raw_article_report.json")
        report_meta = self._load_jin10_report_meta(date, run_id)
        source_title = self._jin10_source_title(raw_payload, report_meta)
        if source_title:
            payload["source_title"] = source_title
        payload["content"] = html_path.read_text(encoding="utf-8")
        payload["format"] = "html"
        payload["path"] = str(html_path.relative_to(self.project_root))
        return payload

    def _is_weekly_storage_report(self, payload: dict[str, Any]) -> bool:
        """Storage outputs are authoritative; legacy rows without report_type are daily."""
        return payload.get("report_type") == "weekly" or payload.get("family") == "jin10_weekly_visual"

    def _is_daily_storage_report(self, payload: dict[str, Any]) -> bool:
        report_type = str(payload.get("report_type") or "").strip().lower()
        family = str(payload.get("family") or "").strip()
        if report_type and report_type != "daily":
            return False
        if family and family != "jin10_daily_visual":
            return False
        if self._has_jin10_non_daily_title_marker(payload.get("title"), payload.get("source_title")):
            return False
        return True

    _JIN10_NON_DAILY_TITLE_MARKERS = ("黄金头条", "投行金评", "财料", "一周热榜精选")

    def _has_jin10_non_daily_title_marker(self, *values: Any) -> bool:
        for value in values:
            text = str(value or "")
            if text and any(marker in text for marker in self._JIN10_NON_DAILY_TITLE_MARKERS):
                return True
        return False

    def _read_optional_jin10_json(self, path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    def _jin10_source_title(self, raw_payload: dict[str, Any] | None, report_meta: dict[str, Any] | None = None) -> str | None:
        title = (raw_payload or {}).get("title") or (report_meta or {}).get("title")
        if title:
            return str(title)
        markdown = str((raw_payload or {}).get("article_markdown") or "")
        for line in markdown.splitlines():
            text = line.strip()
            if text.startswith("#"):
                return text.lstrip("#").strip() or None
        return None

    def _is_explicit_jin10_weekly(self, meta: dict[str, Any]) -> bool:
        category = str(meta.get("category") or "").strip()
        category_code = str(meta.get("category_code") or "").strip()
        title = str(meta.get("title") or "").strip()
        return category_code == "536" or "黄金周报" in category or "黄金周报" in title


    def get_market_odds_snapshot(self, date_str: str | None = None, run_id: str | None = None) -> dict[str, Any] | None:
        base = self.project_root / "storage" / "features" / "snapshots" / "XAUUSD"
        if not base.exists():
            return None
        if date_str is None:
            dates = sorted((d.name for d in base.iterdir() if d.is_dir()), reverse=True)
            if not dates:
                return None
            date_str = dates[0]
        date_dir = base / date_str
        if not date_dir.exists():
            return None
        if run_id:
            run_dir = date_dir / run_id
            snap = self._load_snapshot(run_dir) if run_dir.exists() else None
            return snap.get("market_odds") if snap else None
        for run_dir in sorted((d for d in date_dir.iterdir() if d.is_dir()), reverse=True):
            snap = self._load_snapshot(run_dir)
            if snap and snap.get("market_odds"):
                return snap.get("market_odds")
        return None

    def _load_snapshot(self, run_dir: Path) -> dict[str, Any] | None:
        path = run_dir / "premarket_snapshot.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def get_market_odds_report(self, date_str: str | None = None, run_id: str | None = None) -> dict[str, Any]:
        mo = self.get_market_odds_snapshot(date_str=date_str, run_id=run_id)
        if mo is None:
            return {"status": "unavailable", "aggregate_signal": "unavailable", "aggregate_confidence": 0.0, "source_status": {}, "available_events": [], "unavailable_events": [], "source_refs": []}
        events = mo.get("events", []) if isinstance(mo, dict) else []
        available_events = [e for e in events if isinstance(e, dict) and e.get("status") == "available"]
        unavailable_events = [e for e in events if isinstance(e, dict) and e.get("status") == "unavailable"]
        source_status: dict[str, str] = {}
        for event in available_events:
            probs = event.get("probabilities", {})
            if isinstance(probs, dict):
                for source, data in probs.items():
                    if isinstance(data, dict):
                        if data.get("probability") is not None:
                            source_status[source] = "available"
                        elif source_status.get(source) != "available":
                            source_status[source] = "unavailable"
        return {
            "status": mo.get("status", "unavailable") if isinstance(mo, dict) else "unavailable",
            "aggregate_signal": (mo.get("aggregate_signal") or "unavailable") if isinstance(mo, dict) else "unavailable",
            "aggregate_confidence": mo.get("aggregate_confidence") if isinstance(mo, dict) else 0.0,
            "source_status": source_status,
            "available_events": [{
                "event_id": e.get("event_id"), "event_name": e.get("event_name"), "event_type": e.get("event_type"), "target_value": e.get("target_value"),
                "signal_label": e.get("signal_label"), "final_probability": e.get("final_probability"), "confidence": e.get("confidence"),
                "reliability_score": e.get("reliability_score"), "divergence_score": e.get("divergence_score"), "interpretation": e.get("interpretation"),
            } for e in available_events],
            "unavailable_events": [{"event_id": e.get("event_id"), "event_name": e.get("event_name"), "reason": e.get("interpretation") or "Source data not yet available."} for e in unavailable_events],
            "source_refs": mo.get("source_refs", []) if isinstance(mo, dict) else [],
        }
