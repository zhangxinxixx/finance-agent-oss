"""Reader-facing chart conditions and the following edition's close-by-close check."""

from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from apps.features.research.turn_watch import BAR


def _clock(stamp):
    return datetime.fromisoformat(stamp).astimezone(ZoneInfo("Asia/Shanghai")).strftime("%m-%d %H:%M")


def _close(value, level=None):
    display = f"{value:.2f}"
    return str(value) if display == level and value != float(level) else display


def turn_section(study):
    watch, review = study.get("turn_watch"), study.get("turn_review")
    if not watch:
        return ""
    lines = ["## 黄金转折观察", ""]
    if review:
        report = quote(review["report_id"], safe="")
        lines.append(f"### 上版价位复核 · [查看原报告](/reports/{report})")
        lines.extend(("", f"从北京时间 {_clock(review['available_at'])} 报告可读时起，"
                          f"已核对 {review['observed']} 根 15 分钟收盘。"))
        missing = review["expected"] - review["observed"]
        if missing:
            lines.append(f"本段缺 {missing} 根，以下只列已取得的收盘。")
        lines.append("")
        for level in review["levels"]:
            high = level["side"] == "high"
            verb, back = ("突破", "跌回下方") if high else ("跌破", "收复该价")
            first, reversal = level["confirmed"], level["reversed"]
            if first:
                verdict = f"{_clock(first['at'])} 收在 {_close(first['close'], level['price'])}，确认{verb}"
                if reversal:
                    verdict += f"。{_clock(reversal['at'])} 收在 {_close(reversal['close'], level['price'])}，{back}，{verb}失效"
                elif first["at"] == review["last_close_at"]:
                    verdict += "，待下一根收盘验证"
                else:
                    verdict += f"。后续已见收盘均未{back}"
            elif level["already_beyond"]:
                where = "上方" if high else "下方"
                verdict = (f"发布前已收在{where}（{_close(review['anchor_close'], level['price'])}），"
                           f"发布后尚未确认新的{verb}")
            elif not review["observed"]:
                verdict = "等待可核对的收盘"
            elif missing:
                verdict = f"已有收盘未确认{verb}"
            else:
                verdict = f"收盘未确认{verb}"
            lines.append(f"- **{level['price']}**　{verdict}。")
        lines.append("")
    lines.append("### 本版观察价位")
    lines.append("")
    if watch["levels"]:
        lines.append(f"北京时间 {_clock(watch['last_close_at'])}，Twelve Data 黄金现货 15 分钟收在 "
                     f"{_close(watch['last_close'])} 美元/盎司。")
        lines.append("")
        for level in watch["levels"]:
            high = level["side"] == "high"
            swing, trigger, back = ("高点", "上穿", "下方") if high else ("低点", "跌破", "上方")
            lines.append(f"- **{level['price']}**　{_clock(level['pivot_at'])} 的结构{swing}。"
                         f"等 15 分钟收盘{trigger}。随后收回{back}则失效。")
    elif (not watch["last_close_at"] or
          datetime.fromisoformat(watch["as_of"]) - datetime.fromisoformat(watch["last_close_at"]) > BAR):
        lines.append("截止时缺少最近 15 分钟的现货收盘，本版暂不列新价位。")
    else:
        lines.append("最近连续收盘尚未形成可跟踪的结构高低点。")
    return "\n".join(lines)
