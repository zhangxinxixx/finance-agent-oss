"""Render the same paired observations that produced a report's correlations."""

from hashlib import sha256
from html import escape
from math import ceil
from datetime import UTC, datetime

from apps.renderer.markdown.gold_turn import turn_section

def factor_chart_name(svg):
    return "gold-factors-" + sha256(svg.encode()).hexdigest() + ".svg"


def _coefficient(window):
    n = window["pairs"]
    return f"{window['r']:+.3f}（{n}）" if window["r"] is not None else f"—（{n}）"


def _up_count(sample):
    return f"{sample['gold_up_next']}/{sample['observed']}" if sample["observed"] else "—"


def _scatter(row, left, top, width):
    points = row["points"]
    xs = [p["factor_change"] for p in points]
    ys = [p["gold_pct"] for p in points]
    xmax = max(abs(x) for x in xs) or 1
    ymax = max(abs(y) for y in ys) or 1
    half = (width - 78) / 2
    ox, oy = left + width / 2, top + 97
    sx, sy = half / xmax, 54 / ymax
    title = escape(row["label"])
    unit = escape(row["change_unit"])
    clock = f"{row['bar_minutes']} 分钟" if "bar_minutes" in row else "日度"
    elements = [
        f'<text x="{left+8}" y="{top+20}" class="title">{title} · {clock}</text>',
        f'<text x="{left+8}" y="{top+40}">金价涨跌（%）</text>',
        f'<path d="M{ox-half},{oy}h{2*half} M{ox},{oy-55}v110" stroke="#87949e" fill="none"/>',
        f'<text x="{ox-10}" y="{oy-53}" text-anchor="end">{ymax:.1f}</text>',
        f'<text x="{ox-10}" y="{oy+55}" text-anchor="end">−{ymax:.1f}</text>',
        f'<text x="{ox-half}" y="{top+171}" text-anchor="middle">−{xmax:.2f}</text>',
        f'<text x="{ox+half}" y="{top+171}" text-anchor="middle">{xmax:.2f}</text>',
        f'<text x="{ox}" y="{top+171}" text-anchor="middle">变化（{unit}）</text>',
    ]
    for i, p in enumerate(points):
        x, y = ox + p["factor_change"] * sx, oy - p["gold_pct"] * sy
        latest = i == len(points) - 1
        elements.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{4.5 if latest else 2.7}" '
                        f'fill="{"#a54818" if latest else "#246576"}" opacity="{1 if latest else .55}"/>')
    return "".join(elements)


def _changes_over_time(row, left, top, width):
    """Two strips share real observation times. Separate scales keep bp, %, and index points legible."""
    points = row["points"][-20:]
    dates = [datetime.fromisoformat(p["end"]) for p in points]
    stamps = [(d if d.tzinfo else d.replace(tzinfo=UTC)).timestamp() for d in dates]
    x1, x2 = left + 37, left + width - 38
    x = [x1 + (x2-x1) * (s-stamps[0]) / (stamps[-1]-stamps[0]) for s in stamps]
    parts = []
    for idx, (key, label, unit, color) in enumerate((
        ("factor_change", "因子", row["change_unit"], "#246576"), ("gold_pct", "黄金", "%", "#a54818"),
    )):
        mid = top + 35 + 51*idx
        extent = max(abs(p[key]) for p in points)
        parts.append(f'<text x="{x1}" y="{mid-20}">{label}变化（±{extent:.2f} {escape(unit)}）</text>'
                     f'<path d="M{x1},{mid}H{x2}" stroke="#87949e"/>')
        for xpos, point in zip(x, points, strict=True):
            y = mid - 17 * point[key] / extent if extent else mid
            parts.append(f'<path d="M{xpos:.2f},{mid}V{y:.2f}" stroke="{color}" stroke-width="2.5"/>')
    intraday = "bar_minutes" in row
    label_format = "%m-%d %H:%M" if intraday else "%Y-%m-%d"
    labels = [d.astimezone(UTC).strftime(label_format) if d.tzinfo else d.strftime(label_format) for d in (dates[0], dates[-1])]
    parts.append(f'<text x="{x1}" y="{top+121}">{labels[0]}</text>'
                 f'<text x="{x2}" y="{top+121}" text-anchor="end">{labels[1]}{" UTC" if intraday else ""}</text>')
    return "".join(parts)


def factor_report_appendix(study):
    if not study:
        return "", None
    watch = turn_section(study)
    rows = [*study.get("daily", []), *study.get("intraday", [])]
    shown = [r for r in rows if r["window20"]["r"] is not None or r["window60"]["r"] is not None]
    if not shown:
        return watch, None
    columns = min(3, len(shown))
    width = 640 if columns == 1 else 960
    panel = (width - 24) / columns
    panel_height = 323 if watch else 192
    height = 62 + ceil(len(shown) / columns) * panel_height
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="因子变化与黄金涨跌">',
             f'<rect width="{width}" height="{height}" fill="#faf9f5"/>',
             '<style>text{font:13px sans-serif;fill:#273740}.title{font-size:17px;font-weight:600}</style>',
             '<text x="22" y="28" class="title">因子变化与黄金涨跌</text>',
             '<text x="22" y="50">每点为同一观察区间的因子变化和金价涨跌。橙点为最近一组。</text>']
    lines = ["## 因子与黄金的关系", "",
             "相关系数按变化量计算。日度按共同观察日配对，盘中按同一根已收盘 K 线配对。",
             "", "| 因子 | 周期 | 最后配对 | 近20期 r（配对数） | 近60期 r（配对数） |",
             "| --- | --- | --- | ---: | ---: |"]
    for i, row in enumerate(shown):
        left, top = 12 + (i % columns) * panel, 60 + (i // columns) * panel_height
        parts.append(_scatter(row, left, top, panel))
        if watch:
            parts.append(_changes_over_time(row, left, top+186, panel))
        clock = f"{row['bar_minutes']} 分钟" if "bar_minutes" in row else "日度"
        lines.append(f"| {row['label']} | {clock} | {row['last_pair']['end']} | "
                     f"{_coefficient(row['window20'])} | {_coefficient(row['window60'])} |")
    svg = "".join(parts) + "</svg>"
    lines.extend(("", f"![因子变化与同期黄金涨跌散点图]({factor_chart_name(svg)})"))
    if watch:
        lines.extend(("", "每幅散点图下方按日期对齐最近 20 组以内的变化。上排是因子，下排是黄金，横线表示零变化。"))
    turns = [r for r in shown if r["window20"]["r"] is not None and r["next_gold_baseline"]["observed"]]
    if turns:
        lines.extend(("", "### 因子转向后，黄金下一期怎样走", "",
                      "表内为金价下一期上涨次数／可核对次数。转向指连续两期因子变动方向相反；对照使用该因子同窗口内的可核对记录。",
                      "", "| 因子 | 周期 | 因子转涨后 | 因子转跌后 | 同窗口对照 |",
                      "| --- | --- | ---: | ---: | ---: |"))
        for row in turns:
            clock = f"{row['bar_minutes']} 分钟" if "bar_minutes" in row else "日度"
            pair = row["after_factor_turn"]
            lines.append(f"| {row['label']} | {clock} | {_up_count(pair['up'])} | {_up_count(pair['down'])} | "
                         f"{_up_count(row['next_gold_baseline'])} |")
    if watch:
        lines[:0] = [watch, ""]
    return "\n".join(lines), svg
