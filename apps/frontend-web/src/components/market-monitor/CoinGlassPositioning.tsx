import { FAStatusPill } from "@/components/shared/FAStatusPill";
import type { CoinGlassSnapshot, useCoinGlass } from "@/hooks/useCoinGlass";

const bjt = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", dateStyle: "medium", timeStyle: "medium", hour12: false,
});
const openInterestUrl = "https://www.coinglass.com/zh/open-interest/XAU";
const futuresUrl = "https://www.coinglass.com/zh/currencies/XAU/futures";

function amount(value: number | null, unit = "", signed = false, digits = 2) {
  if (value == null || !Number.isFinite(value)) return "—";
  return value.toLocaleString("zh-CN", {
    notation: unit === " 美元" ? "compact" : "standard",
    maximumFractionDigits: digits, signDisplay: signed ? "exceptZero" : "auto",
  }) + unit;
}

function Snapshot({ data }: { data: CoinGlassSnapshot }) {
  const { metrics: m, positioning, distribution, reference_market: ref, funding_coverage: coverage } = data;
  const fundingLabel = coverage?.included != null && coverage.eligible != null
    ? `费率覆盖 ${coverage.included}/${coverage.eligible} 个市场` : "费率仅覆盖部分市场";
  return <>
    <div className="orderflow-dateline">
      <strong>价格与持仓观测于 {bjt.format(new Date(data.observed_at))}</strong>
      <FAStatusPill tone={data.status === "partial" ? "warn" : "neutral"} dot={false}>
        {data.funding_status === "partial" ? fundingLabel : data.status === "partial" ? "部分数据可用" : "手动快照"}
      </FAStatusPill>
      <span>截至观测时的 24 小时 · 合约市场研究推断</span>
    </div>
    <h3>{positioning?.headline ?? "历史快照缺少持仓数量变化，无法研判增减仓"}</h3>
    {positioning && <p>{positioning.detail}<br />{positioning.cross_check}</p>}
    <dl className="cg-facts">
      <div><dt>合约价格</dt><dd>{amount(m.price_usd, " 美元")}</dd>
        <dd>涨跌 {amount(m.price_change_pct_24h, "%", true)}</dd></div>
      <div><dt>聚合持仓量 OI</dt><dd>{amount(m.open_interest_xau, " XAU")}</dd>
        <dd>增减 {amount(m.open_interest_change_xau_24h, " XAU", true)}</dd></div>
      <div><dt>主动成交净额 Delta</dt><dd>{amount(m.futures_net_flow_24h_usd, " 美元", true)}</dd>
        <dd>主动买入占比 {amount(m.taker_buy_pct_24h, "%")}</dd></div>
      <div><dt>空头强平</dt><dd>{amount(m.short_liquidations_24h_usd, " 美元")}</dd>
        <dd>多头强平 {amount(m.long_liquidations_24h_usd, " 美元")}</dd></div>
    </dl>
    <p className="gold-orderflow-note">CoinGlass 的全市场数据独立于 Gate 单平台。每份合约都有多空双方，总持仓无法拆出各自开平仓手数。此处 Delta 是过去 24 小时的主动买卖净额，不能滚动累加成 CVD。</p>
    <details className="orderflow-disclosure">
      <summary>成交、费率与快照来源</summary>
      <p>主动买入 {amount(m.taker_buy_24h_usd, " 美元")} · 主动卖出 {amount(m.taker_sell_24h_usd, " 美元")} · 买卖比 {amount(m.taker_buy_sell_ratio_24h, "", false, 4)}</p>
      <p>成交额 {amount(m.volume_24h_usd, " 美元")}（{amount(m.volume_change_pct_24h, "%", true)}） · XAU 名义持仓 {amount(m.open_interest_usd, " 美元")}（{amount(m.open_interest_change_pct_24h, "%", true)}）</p>
      <p>资金费率（折合 8 小时）{amount(m.funding_rate_pct_8h, "%", false, 6)} · 年化 {amount(m.funding_rate_annualized_pct, "%", false, 4)}
        {data.funding_status === "partial" && ` · ${fundingLabel}`}
        {coverage?.source_time_known === false && " · 费率源时间未知"}</p>
      <p>参考合约 {ref.exchange} {ref.instrument} · 24h 低 / 高 {amount(m.low_price_24h_usd, " 美元")} / {amount(m.high_price_24h_usd, " 美元")}
        {data.range_status === "stale" && " · 高低价已过时，未采用"}</p>
      <p className="gold-orderflow-note">采集于 {bjt.format(new Date(data.retrieved_at))} · 快照 {data.snapshot_id}</p>
    </details>
    {distribution && <details className="orderflow-disclosure">
      <summary>{distribution.venues.length} 家平台持仓分布 · {distribution.symbols.join(" / ")}</summary>
      <p>{distribution.symbols.join(" / ")} 合计 {amount(distribution.open_interest_usd, " 美元")} · 单独统计 XAU 为 {amount(m.open_interest_usd, " 美元")}</p>
      <p className="gold-orderflow-note">平台分布观测于 {bjt.format(new Date(distribution.observed_at))}。份额按本表合计计算，来源未逐行区分合约代码。</p>
      <table className="market-v338-table" aria-label="平台持仓分布">
        <thead><tr><th>平台</th><th>持仓金额</th><th>份额</th><th>24h 金额变化</th></tr></thead>
        <tbody>{distribution.venues.map(row => <tr key={row.name}>
          <th scope="row">{row.name}</th><td>{amount(row.oi_usd, " 美元")}</td><td>{amount(row.share_pct, "%")}</td>
          <td>{amount(row.change_pct_24h, "%", true)}</td>
        </tr>)}</tbody>
      </table>
    </details>}
  </>;
}

export function CoinGlassPositioning({ saved, capture }: ReturnType<typeof useCoinGlass>) {
  const data = saved.data?.snapshot;
  const sourceUrl = data ? data.source_url : openInterestUrl;
  const failed = saved.data?.last_attempt?.status === "failed";
  return <section className="cg-positioning" aria-labelledby="cg-heading">
    <div className="gold-orderflow-section-heading">
      <h2 id="cg-heading">XAU 全市场合约持仓 {sourceUrl === openInterestUrl || sourceUrl === futuresUrl
        ? <a className="gold-orderflow-reference" href={sourceUrl} target="_blank" rel="noreferrer">CoinGlass ↗</a>
        : "CoinGlass"}</h2>
      <button type="button" className="v338-btn v338-btn-sm" disabled={capture.isPending || saved.isFetching}
        onClick={() => capture.mutate()}>{capture.isPending ? "正在采集…" : "采集一次"}</button>
    </div>
    {saved.isPending && <p role="status">正在读取本地快照…</p>}
    {saved.isError && <p role="alert">本地快照读取失败。{data && "下方保留上次读数。"}</p>}
    {(failed || capture.isError) && <p role="alert">{failed ? "最近一次采集失败。" : "本次采集结果未确认，请先重新读取。"}{data && "下方为已保存的快照。"}</p>}
    {capture.isSuccess && !saved.isError && <p role="status">{capture.data.snapshot_id !== data?.snapshot_id
      ? "本次快照与当前显示的版次不同，请核对来源时间。" : capture.data.inserted ? "已保存本次快照。" : "来源数据未变，已保留原快照。"}</p>}
    {data ? <Snapshot data={data} /> : saved.isSuccess &&
      <p>尚无本地快照。点击「采集一次」读取一页 CoinGlass 数据，查看过去 24 小时增减仓、主动买卖与强平。不会自动采集。</p>}
  </section>;
}
