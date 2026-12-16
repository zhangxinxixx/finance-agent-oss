export type CMEV338Tab =
  | "structure"
  | "contracts"
  | "chain"
  | "smile"
  | "volatility"
  | "gex"
  | "flow"
  | "walls"
  | "levels"
  | "basis"
  | "quality";

export interface CMEV338TabOption {
  id: CMEV338Tab;
  label: string;
}

export const CME_V338_CHAIN_TABS: CMEV338TabOption[] = [
  { id: "structure", label: "持仓与成交" },
  { id: "contracts", label: "合约与移仓" },
  { id: "chain", label: "全链明细" },
  { id: "smile", label: "隐波与偏斜" },
  { id: "volatility", label: "波幅与期限" },
  { id: "gex", label: "Greeks / GEX" },
  { id: "flow", label: "资金行为" },
  { id: "walls", label: "动态墙位" },
];

export const CME_V338_EXECUTION_TABS: CMEV338TabOption[] = [
  { id: "levels", label: "关键位复核" },
  { id: "basis", label: "期现基差" },
  { id: "quality", label: "核验记录" },
];

export type CMEV4WorkstreamId = "overview" | "vol" | "flow" | "chain" | "validation";

export interface CMEV4Workstream {
  id: CMEV4WorkstreamId;
  label: string;
  tabs: CMEV338Tab[];
}

export const CME_V4_WORKSTREAMS: CMEV4Workstream[] = [
  { id: "overview", label: "总览与墙位", tabs: ["structure", "walls", "gex"] },
  { id: "vol", label: "波动率与期限", tabs: ["smile", "volatility"] },
  { id: "flow", label: "合约与资金", tabs: ["contracts", "flow"] },
  { id: "chain", label: "全链明细", tabs: ["chain"] },
  { id: "validation", label: "关键位与核验", tabs: ["levels", "basis", "quality"] },
];

export function resolveCMEWorkstream(tab: CMEV338Tab): CMEV4Workstream {
  return CME_V4_WORKSTREAMS.find((ws) => ws.tabs.includes(tab)) ?? CME_V4_WORKSTREAMS[0];
}

export interface CMEV338ReadingGuide {
  lead: string;
  items: Array<[string, string]>;
  use: string;
  links: Array<[CMEV338Tab, string]>;
}

// 与后端 IntentType 共用完整标识。I3_breakout_watch 等旧标签不能只按编号匹配。
export const CME_INTENTS = [
  { id: "I1", type: "I1_defensive", name: "防守结构", verify: "看跌持仓是否连续增加，下行隐波是否同步走高？", route: "smile" },
  { id: "I2", type: "I2_structured_rebalance", name: "结构再平衡", verify: "近月减仓和远月增仓是否集中在相近行权价？", route: "contracts" },
  { id: "I3", type: "I3_trap", name: "诱多/诱空", verify: "价格突破后是否迅速回到关键位内，新增持仓能否延续？", route: "levels" },
  { id: "I4", type: "I4_trend_launch", name: "趋势启动", verify: "同合约价格突破后，成交和持仓是否持续扩张？", route: "structure" },
] as const;

export function cmeIntent(type: string | null | undefined) {
  const key = type?.trim().toUpperCase().replace(/^L(?=\d_)/, "I");
  return CME_INTENTS.find(item => key === item.type.toUpperCase() || key === item.id);
}

export const CME_V338_READING_GUIDES: Record<CMEV338Tab, CMEV338ReadingGuide> = {
  structure: {
    lead: "看资金集中在哪些价格，以及今天哪些位置增加或退出了仓位。先看现价附近，再看远端。",
    items: [
      ["看涨 / 看跌", "看涨期权与看跌期权的未平仓分布反映不同行权价的库存集中区，不能直接等价于多空方向。"],
      ["OI / ΔOI", "OI 是未平仓合约数。研究变化取两次研究样本之差，逐档 ΔOI 取公告原印值。"],
      ["成交量 / PCR", "成交量看交易活跃度；PCR = 看跌 ÷ 看涨，高低反映相对规模，不能直接当成看多或看空。"],
      ["研究范围", "研究合计按快照的到期月和入库范围汇总。分布图按公告链的主力月和所选窗口查询。月度公告合计覆盖该月完整行权价。"],
    ],
    use: "先看期货基准附近的持仓和增减仓，再结合移仓、IV 和价格路径确认。",
    links: [["contracts", "再看是否移仓"], ["walls", "定位关键区域"]],
  },
  contracts: {
    lead: "区分资金是在退出黄金，还是把即将到期的仓位换到了下一月份。",
    items: [
      ["OG / GC", "OG 是黄金期权，GC 是对应黄金期货，不同到期月需按各自标的分析。"],
      ["近月 / 远月", "越接近到期，价格附近的期权对标的波动越敏感；远月体现较长时间的风险定价。"],
      ["移仓 / 月差", "近月减仓、远月增仓规模接近时优先考虑展期而非单向抛售。"],
      ["净 GEX 分布", "各到期月的 Gamma 敏感度独立计算，避免把临近到期波动误判为长期结构。"],
    ],
    use: "对照近月与远月 ΔOI 方向和规模，确认是仓位展期还是净撤离。",
    links: [["flow", "继续查资金行为"], ["volatility", "比较期限风险"]],
  },
  chain: {
    lead: "这里是期权行权价明细库。按行权价、方向与排序定位具体档位，核验大持仓与异常变化。",
    items: [
      ["行权价 K", "期权约定的执行价格（GC 期货坐标），不是当前现货黄金报价。"],
      ["OI / ΔOI / 成交", "均按合约张数统计；大宗与协议交易单独核对，不与常规成交混淆。"],
      ["WallScore", "综合持仓规模、变化与距离的相对关注度分数，不代表支撑/阻力胜率。"],
      ["接口覆盖", "当前展示后端接口返回的全部可观测行权价明细，不伪造未下发的逐腿字段。"],
    ],
    use: "日常分析先筛现价附近、按 OI 或 |ΔOI| 排序；需要解释某个墙位或异动时再细查明细。",
    links: [["structure", "返回持仓与成交"], ["quality", "核对数据质量"]],
  },
  smile: {
    lead: "先看同一合约的平值隐波，再看两侧价差扩大还是收窄。切换到「本期各月」可比较近月与次月。",
    items: [
      ["IV 隐含波动率", "从期权结算价反推，按年化百分比表示。26% 的隐波不能读成到期前会涨跌 26%。"],
      ["ATM 平值", "对应靠近期货基准的期权。同一交易日，哪一期平值隐波更高，哪一期的年化波动定价就更高。"],
      ["25Δ 和 10Δ", "Delta 衡量期权价格对期货价格的敏感度。这里按绝对值分档，10Δ 比 25Δ 更远离平值。10Δ 不能直接读成下跌概率 10%。"],
      ["偏斜 Skew", "本页用同档看跌隐波减看涨隐波，正值表示看跌相对更贵。偏斜上升也可能是看涨隐波降得更快。"],
      ["与上期对比", "实线为本期，虚线为上期。只比较两期共同的合约和档位。旧版没有保存变化量时，只并列能核对原件的两期读数。"],
      ["百分点", "两项隐波的差值。先按未舍入的读数计算，再分别显示，所以直接用表中数字相减可能差 0.01 个百分点。"],
    ],
    use: "判断保护是否在变贵，需要核对同一到期月、同一 Delta 档的前后两次报价。留意初步公告与终版的区别。",
    links: [["volatility", "估算价格波动范围"], ["gex", "查看对冲敏感度"]],
  },
  volatility: {
    lead: "把年化 IV 转成未来几天的理论波动尺度，帮助判断行情是否处于高波动环境、目标距离是否合理。",
    items: [
      ["ATM IV", "接近平值的隐含波动率，越高表示期权定价中的预期波动幅度越大。"],
      ["理论波幅 ±1σ", "用期货基准 F × ATM IV × √(天数/365) 估计一倍标准差尺度，上限为到期剩余天数。"],
      ["期限差", "近月 IV 高于远月常反映短期事件风险，需结合日历事件与到期结构阅读。"],
      ["25Δ / 10Δ", "10Δ 更远离平值，用于观察尾部保险定价。"],
    ],
    use: "调整试算天数，核对预期波幅与持仓周期、止损及第一障碍的距离是否匹配。",
    links: [["smile", "看波动率偏斜"], ["walls", "对照真实结构候选"]],
  },
  gex: {
    lead: "看价格走到不同位置时，期权组合的对冲敏感度如何变化；用于研究震荡缓冲或突破加速的条件。",
    items: [
      ["Gamma / GEX", "GEX 表示标的变动 1% 时的美元 Gamma 敏感度代理，受持仓与到期时间共同影响。"],
      ["正负 GEX / 零点", "正 Gamma 倾向抑制波动，负 Gamma 倾向放大波动；Gamma Zero 为代理变号参考位。"],
      ["研究代理边界", "真实做市商净头寸不可直接观测，GEX 仅作结构代理而非自动开仓信号。"],
      ["DEX / Vega / Theta", "按到期月汇总的 Delta 美元敞口、波动率敏感度与时间衰减。"],
    ],
    use: "价格靠近 Gamma Zero 或高敏感区时，重点观察突破后的成交、回踩与波动扩张。",
    links: [["walls", "定位敏感价格区域"], ["flow", "核对对冲竞争解释"]],
  },
  flow: {
    lead: "用下一期公告和同合约价格检验资金行为假设。模型评分衡量证据匹配程度，不能当作胜率。",
    items: CME_INTENTS.map(item => [`${item.id} ${item.name}`, item.verify]),
    use: "公告原印 ΔOI 与两个研究样本的持仓差可能不同。大宗交易已包含在协议成交量中。",
    links: [["levels", "验证真实价格行为"], ["chain", "查看证据明细"]],
  },
  walls: {
    lead: "把持仓规模、Gamma 敏感度、增减仓、成交和距离综合起来，找出上下方最值得观察的价格区。",
    items: [
      ["墙位", "行权价库存或交易集中区，价格接近时可能触发较强的参与或对冲活动。"],
      ["WallScore", "相对关注度综合评分，分数越高越值得优先研究，不等于支撑/阻力成功率。"],
      ["上方 / 下方候选", "以当前 GC 价格锚为界分别筛选，位置随窗口与筛选条件动态更新。"],
      ["价格确认", "库存候选需经过同合约 GC 触及、拒绝或突破回踩确认后才具备执行参考价值。"],
    ],
    use: "优先选现价附近的上方/下方候选，去关键位复核确认，再经期现基差映射至现货。",
    links: [["levels", "复核墙位是否有效"], ["basis", "换算现货区域"]],
  },
  levels: {
    lead: "检查期权关键位与当前价格锚的相对位置，结合三路径与条件策略判断哪些位置仍具观察价值。",
    items: [
      ["报告锚点 / 实时参考", "公告结算锚点用于复现原结构，实时参考用于观察后续价格相对位置。"],
      ["动态角色", "随价格移动，原支撑可能转为上方阻力，原阻力可能转为下方回踩位。"],
      ["三路径情景", "向上突破、区间震荡、向下破位三种条件，分别列出触发、目标与失效条件。"],
      ["坐标系隔离", "GC 期货关键位不得未经同步基差直接当作 XAUUSD 现货下单点位。"],
    ],
    use: "先核对结构关键位与三路径触发条件，再去期现基差页查看现货映射区间。",
    links: [["basis", "核对期现报价与映射"]],
  },
  basis: {
    lead: "期权行权价属于 GC 期货，不是 XAUUSD。用同步基差把期货关键位转换为现货观察带。",
    items: [
      ["基差定义", "基差 = GC 期货价 − XAUUSD 现货价；正值为期货升水，负值为贴水。"],
      ["映射区间", "GC 关键位 K 映射到现货区间 [K − (基差 + 容差), K − (基差 − 容差)]。"],
      ["同窗约束", "不同时间点的期货结算价与现货报价不能直接相减作为实测基差。"],
      ["本地试算边界", "后端未提供同步实测基差时，仅支持本地假设试算并明确标注非实测口径。"],
    ],
    use: "核对当前基差状态与假设容差，将 GC 墙位映射为 XAUUSD 观察带并等待现货自身结构确认。",
    links: [["levels", "返回关键位复核"]],
  },
  quality: {
    lead: "判断这份期权研究的数据是否完整、模型是否可靠。主要在数据异常或结论变化时查看。",
    items: [
      ["初步 / 终版", "初步公告和终版分开保留，后一次不会盖掉前一次。"],
      ["怎么读", "成交和持仓、模型计算结果、解释判断分开看。"],
      ["质量提示", "零成交、极端波动率、基差未核对和预览观测会单独提示。"],
      ["来源", "交易日、公告阶段和来源名称可以回到原始公告。"],
    ],
    use: "当图表出现空缺或结论发生显著切换时，优先检查本页质量提示与溯源记录。",
    links: [["chain", "追查行权价明细"], ["gex", "查看模型敏感性"]],
  },
};
