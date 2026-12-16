import { useMemo } from "react";
import type { EChartsOption } from "echarts";
import { EChartBox, type EChartPalette } from "@/components/charts/EChartBox";
import type { IntradayPaFrame, Playbook } from "@/types/intraday-plan";
import { time } from "./intradayPlanLabels";

export default function IntradayPaChart({ frame, book }: { frame: IntradayPaFrame; book?: Playbook }) {
  const option = useMemo(() => (palette: EChartPalette): EChartsOption => {
    const levels = [];
    const nums = book?.execution_numbers;
    for (const [name, raw] of [["最差入场", nums?.worst_acceptable_price], ["止损", nums?.stop_price], ["TP1", nums?.tp1_price]] as const) {
      if (raw != null && raw !== "" && Number.isFinite(Number(raw))) levels.push({ name, yAxis: Number(raw) });
    }
    return {
      animation: false, grid: { left: 3, right: 60, top: 15, bottom: 24 },
      tooltip: { trigger: "axis", renderMode: "richText", confine: true, axisPointer: { type: "cross" } },
      xAxis: { type: "category", data: frame.candles.map((c) => time(c.close_at)),
        axisLabel: { color: palette.inkMuted, hideOverlap: true, fontSize: 10 },
        axisLine: { lineStyle: { color: palette.grid } } },
      yAxis: { type: "value", position: "right", scale: true, splitNumber: 3,
        axisLabel: { color: palette.inkMuted, fontSize: 10 }, splitLine: { lineStyle: { color: palette.grid } } },
      series: [{ type: "candlestick", name: "已收盘 K 线", dimensions: ["开", "收", "低", "高"],
        data: frame.candles.map((c) => [c.open, c.close, c.low, c.high]),
        itemStyle: { color: palette.emerald, color0: palette.rose, borderColor: palette.emerald, borderColor0: palette.rose },
        markLine: { symbol: "none", silent: true,
          lineStyle: { color: palette.gold, type: "dashed", width: 1 },
          label: { position: "insideEndTop", formatter: "{b}", color: palette.ink3, fontSize: 10 },
          data: levels } }],
    };
  }, [frame, book]);
  return <div role="img" aria-label={`${frame.timeframe} 已收盘 K 线，末根收盘 ${frame.candles[frame.candles.length - 1]?.close}`}>
    <EChartBox option={option} height={153} />
  </div>;
}
