import type { ReactNode } from "react";
import type { OptionPriceMap } from "@/types/intraday-plan";
import { band, editionLabel, label, levelStates, value } from "./intradayPlanLabels";

export function IntradayDisclosure({
  title,
  subtitle,
  badge,
  children,
  onOpenChange,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  badge?: ReactNode;
  children: ReactNode;
  onOpenChange?: (open: boolean) => void;
}) {
  return (
    <details
      className="intraday-drawer"
      onToggle={onOpenChange ? event => onOpenChange(event.currentTarget.open) : undefined}
      onKeyDown={(event) => {
        if (event.key === "Escape" && event.currentTarget.open) {
          event.preventDefault();
          event.currentTarget.open = false;
          event.currentTarget.querySelector("summary")?.focus();
        }
      }}
    >
      <summary className="intraday-drawer-summary">
        <span className="intraday-drawer-heading">
          <span className="intraday-drawer-caret" aria-hidden="true" />
          <span className="intraday-drawer-title">{title}</span>
          {subtitle && <span className="intraday-drawer-subtitle">{subtitle}</span>}
        </span>
        {badge && <span className="intraday-drawer-badge">{badge}</span>}
      </summary>
      <div className="intraday-drawer-body">{children}</div>
    </details>
  );
}

export function IntradayOptionMapDrawer({ map }: { map: OptionPriceMap | null }) {
  const mapped = map?.sync_basis?.status === "mapped";
  const gamma = map?.estimated_gamma;
  const edText = editionLabel(map?.edition);
  const badgeText = mapped
    ? `已映射 · 基差 ${value(map?.sync_basis?.basis_usd)}`
    : map?.edition && map.edition !== "NONE"
      ? edText
      : "期货结构尚未发布";

  return (
    <IntradayDisclosure
      title={
        <span className="intraday-drawer-title-row">
          <span>期权价格地图</span>
          {map?.bulletin_trade_date && <small>{map.bulletin_trade_date}</small>}
        </span>
      }
      subtitle={edText}
      badge={badgeText}
    >
      {!map || !Object.keys(map).length ? (
        <p className="intraday-drawer-empty">本批暂无期权地图数据。</p>
      ) : (
        <div className="intraday-map">
          <section className="intraday-map-tier">
            <div className="intraday-map-tier-head">
              <h3>观测到的期货行权价</h3>
              <span className="intraday-tier-tag">CME 原始观测</span>
            </div>
            {map.observed_strikes?.length ? (
              <div className="intraday-table-wrap">
                <table>
                  <thead>
                    <tr>
                      {["到期", "期货行权价", "看涨持仓", "看跌持仓", "持仓变化", "成交量", "协商成交 看涨 / 看跌"].map((s) => (
                        <th key={s}>{s}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {map.observed_strikes.map((row, i) => (
                      <tr key={i}>
                        <td>{row.expiry ?? "—"}</td>
                        <td>{value(row.strike)}</td>
                        <td>{value(row.call_oi)}</td>
                        <td>{value(row.put_oi)}</td>
                        <td>{value(row.delta_oi)}</td>
                        <td>{value(row.volume)}</td>
                        <td>
                          {value(row.pnt?.CALL)} / {value(row.pnt?.PUT)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="intraday-map-empty">暂无期货行权价观测。</p>
            )}
          </section>

          <section className="intraday-map-tier">
            <div className="intraday-map-tier-head">
              <h3>换算后的现货区间</h3>
              <span className="intraday-tier-tag" data-tone={mapped ? "support" : "mixed"}>
                {mapped ? "同刻基差已换算" : "尚未换算到现货"}
              </span>
            </div>
            {mapped ? (
              <>
                <p className="intraday-map-note">
                  同刻基差 <strong>{value(map.sync_basis?.basis_usd)} USD/oz</strong> · 关键位五态包括
                  {Object.values(levelStates).join("、")}。
                </p>
                {map.calculated_spot_zones?.length ? (
                  <div className="intraday-table-wrap">
                    <table>
                      <thead>
                        <tr>
                          {["到期", "区域", "期货行权价", "换算现货区间", "公告后走势"].map((s) => (
                            <th key={s}>{s}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {map.calculated_spot_zones.map((row, i) => (
                          <tr key={i}>
                            <td>{row.expiry ?? "—"}</td>
                            <td>{label(row.role)}</td>
                            <td>{value(row.strike)}</td>
                            <td>{band(row.mapped_spot_band?.[0], row.mapped_spot_band?.[1])}</td>
                            <td>{label(row.state)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="intraday-map-empty">暂无换算区间。</p>
                )}
              </>
            ) : (
              <p className="intraday-map-note">
                同刻基差还没换到现货，下面仍是期货价格。{map.sync_basis?.reason_code ? label(map.sync_basis.reason_code) : ""}
              </p>
            )}
          </section>

          <section className="intraday-map-tier">
            <div className="intraday-map-tier-head">
              <h3>估计的 Gamma 位置</h3>
              <span className="intraday-tier-tag" data-tone="mixed">模型估计，不是库存</span>
            </div>
            {gamma ? (
              <div className="intraday-gamma-box">
                <p className="intraday-gamma-values">
                  期货 Gamma 翻转位 {value(gamma.gamma_flip_gc_proxy)}
                  {mapped && (
                    <>
                      {" "}· 现货 Gamma 翻转位 {value(gamma.gamma_flip_spot_proxy)}
                    </>
                  )}
                  {gamma.pin_zone?.map((pin, i) => (
                    <span key={i}>
                      {" "}· 持仓集中价 {value(pin.strike)} {pin.expiry}
                    </span>
                  ))}
                </p>
                {(gamma.method || gamma.assumption_note) && (
                  <p className="intraday-map-note">
                    {gamma.method} {gamma.assumption_note}
                  </p>
                )}
                {gamma.dealer_position_unknown && (
                  <p className="intraday-gamma-caution">
                    <strong>做市商持仓未知</strong>
                  </p>
                )}
              </div>
            ) : (
              <p className="intraday-map-empty">Gamma 估计暂缺。</p>
            )}
          </section>
        </div>
      )}
    </IntradayDisclosure>
  );
}
