import { useId } from 'react';
import { Link } from 'react-router-dom';
import type { BriefPriceMap, GoldWorkspace, MarketCommentary } from '@/types/gold-workspace';
import { goldNumber } from '@/components/gold-workspace/GoldEvidenceMatrix';
import { researchTime } from '@/components/gold-workspace/goldPresentation';

const editionDate = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' });
const cutoffLabel = (value: string) => researchTime(value).replace(/:\d{2} 北京时间$/, ' 北京时间');

export function activeCommentary(data: GoldWorkspace | null, now: number) {
  const brief = data?.market_commentary;
  if (!data || !brief) return null;
  const cutoff = Date.parse(brief.as_of);
  if (cutoff > now || editionDate.format(cutoff) !== editionDate.format(now)) return null;
  const { research } = data;
  if (research.status === 'current' && research.latest_status === 'available'
    && research.as_of && Date.parse(research.as_of) >= cutoff) return null;
  return brief;
}

export function HomeDailyBrief({ brief }: { brief: MarketCommentary }) {
  return <section className="home-brief-reading" aria-label="本期市场分析">
    <p className="home-edition-dateline"><time dateTime={brief.as_of}>{cutoffLabel(brief.as_of)}</time><span>{brief.attribution}</span></p>
    <h2 className="home-brief-title">{brief.headline}</h2>
    <dl className="home-brief-lines">
      <div><dt>涨跌解释</dt><dd>{brief.driver}</dd></div>
      <div><dt>宏观背景</dt><dd>{brief.macro}</dd></div>
      <div><dt>条件策略</dt><dd>{brief.strategy}</dd></div>
    </dl>
    <Link className="home-report-link" to={'/reports/' + encodeURIComponent(brief.report_id)}>阅读全文</Link>
  </section>;
}

export function HomePriceMap({ map }: { map: BriefPriceMap }) {
  const captionId = useId();
  const rows = [...map.zones].sort((a, b) => b.high - a.high);
  const values = [map.bid, map.ask, ...rows.flatMap(zone => [zone.low, zone.high])];
  const min = Math.min(...values), max = Math.max(...values);
  const position = (value: number) => max === min ? 50 : 4 + 92 * (value - min) / (max - min);
  const label = (value: number) => goldNumber(value, Number.isInteger(value) ? 0 : 2);
  return <figure className="home-price-map" aria-labelledby={captionId}>
    <figcaption id={captionId}><span>{map.source} · 买价</span><strong>{goldNumber(map.bid)} <small>美元/盎司</small></strong>
      <span>卖价 {goldNumber(map.ask)} · {cutoffLabel(map.observed_at)}</span></figcaption>
    <p className="home-price-comparison">{map.comparison}</p>
    <div className="home-map-key"><i aria-hidden="true" /> 买价位置</div>
    <ol className="home-map-rows" aria-label="现货价位，由高到低">{rows.map(zone => <li key={zone.label}>
      <span>{zone.label}</span>
      <div className="home-map-track" aria-hidden="true">
        <i className="home-map-bid" style={{ left: position(map.bid) + '%' }} />
        <b className={zone.low === zone.high ? 'home-map-point' : 'home-map-band'}
          style={{ left: position(zone.low) + '%', width: (position(zone.high) - position(zone.low)) + '%' }} />
      </div>
      <strong>{zone.low === zone.high ? label(zone.low) : label(zone.low) + '–' + label(zone.high)}</strong>
    </li>)}</ol>
  </figure>;
}
