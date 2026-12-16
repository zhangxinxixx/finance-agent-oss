import type { ResearchIdentity as Identity } from "@/types/research-identity";
import { beijingTime } from "@/components/dashboard/DashboardResearchBriefModel";

export function ResearchIdentity({ identity }: { identity?: Identity | null }) {
  const validity = identity?.key_level_validity;
  const time = (value?: string | null) => value ? beijingTime(value) : "未知";
  const status = { active: "有效", expired: "已失效", unavailable: "不可用", historical: "历史参考" };
  return <section aria-label="研究时点与点位有效性" className="fa-muted-text">
    <p>交易日：{identity?.trade_date ?? "未知"} · 点位状态：{validity ? status[validity.status] : "未知"}</p>
    <p>研究数据时点：{time(identity?.data_as_of)} · 点位数据时点：{time(validity?.data_as_of)}</p>
    <p>有效截止：{time(validity?.valid_until)} · 整理时间：{time(identity?.generated_at)}</p>
  </section>;
}
