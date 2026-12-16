// Relationships describe the business flow. A visible edge does not prove a particular run consumed a record.
export const columns = ["数据来源", "采集与入库", "加工与校验", "分析与决策", "交付与复盘"];
export const lanes = ["宏观研究", "现货与策略", "期权结构", "事件与快讯", "质量与运维"];
export type Chain = {
  id: string; title: string; summary: string; col: number; row: number; from: string[];
  source: string; steps: string[]; output: string; time?: string; href?: string;
  clocks?: string[]; kinds?: string[]; evidence?: string[]; model?: string;
};
const data = "/data-ingestion", ops = "/processing-monitor", study = "/dashboard/analysis";
const option = "/cme-options", market = "/market-monitor#market-cross-asset", rates = "/rates-dollar?section=real";
const news = "/event-flow?tab=live";
export const chains: Chain[] = [
  {
    id: "economy", title: "宏观与资金", summary: "美债 · 美元 · ETF · CFTC", col: 0, row: 0, from: [],
    source: "美国财政部、FRED、美联储、BLS、CNBC、SSGA 与 CFTC",
    steps: ["按各来源的发布日取数", "记录原始单位、报告期和采集时间"],
    output: "利率、美元、能源、就业与持仓观测。周频持仓与日频价格分别标时。", href: data,
  },
  {
    id: "macro", title: "宏观采集", summary: "官方曲线与经济序列", col: 1, row: 0, from: ["economy"],
    source: "财政部名义与实际收益率、FRED、财政余额、黄金基金、期货持仓及增长数据",
    time: "盘前工作日 08:30。独立日频利率任务在纽约工作日 18:30，夏令次日 06:30，冬令次日 07:30。",
    steps: ["并行抓取官方序列和披露文件，记录每个来源的失败与缺口", "统一单位并按可见时点校验，写入观测事实", "独立利率采集只补充事实，完整指标快照由宏观加工生成"],
    output: "带来源版本和观察日的宏观明细。", clocks: ["daily_yields_refresh_schedule"], kinds: ["macro_collect","warehouse:macro"], href: data,
  },
  {
    id: "factors", title: "因子与资金快照", summary: "利差 · 通胀 · 流动性", col: 2, row: 0, from: ["macro"],
    source: "本批次已入库且在截止时间可见的宏观事实",
    steps: ["区分官方实际收益率与合成口径，计算期限利差", "按各指标自己的比较窗口形成变化", "分开期货单独口径与合并持仓，绑定黄金 ETF 披露"],
    output: "宏观快照、通胀就业背景、资金证据和首页跨市场对比。", evidence: ["macro"], href: rates,
  },
  {
    id: "premarket", title: "盘前综合研判", summary: "多源合并 · 研究复核", col: 3, row: 0, from: ["factors","structure","walls","events"],
    source: "宏观、现货结构、期权墙位与事件证据。各分支在同一批次汇合。",
    time: "工作日 08:30 北京时间。手动补跑与定时触发分开记录。",
    steps: ["检查行情与来源资格，冻结本批输入", "形成主线和竞争解释，核查证据覆盖", "综合归因并复核数字、因果和发布资格"],
    output: "盘前研究快照、主线判断与报告候选。执行完成与报告获准发布分开判定。",
    model: "研究规划、证据复核、综合写作和因果审查按条件调用。", clocks: ["premarket_daily"], kinds: ["premarket"], evidence: ["premarket","morning","composite"], href: study,
  },
  {
    id: "report", title: "宏观周报与早报", summary: "周末研判 · 工作日跟踪", col: 4, row: 0, from: ["premarket"],
    time: "北京时间周日 12:10 生成黄金宏观周报，12:30 生成市场风险周报。工作日 10:00 出早报。",
    source: "本机行情、宏观与持仓、期权公报、新闻、纽约联储操作和财政部公告",
    steps: ["周日核对午间新闻，复盘上周行情并提出下周判断", "独立核对信用、流动性和国债结算计划，冻结当周市场风险证据", "周一用复市后的价格检验黄金宏观周报，随后逐日接续早报", "核验正文与来源，按实际截止时间归档"],
    output: "综合研究可查看市场风险周报。报告中心保留两类周报和早报。",
    clocks: ["gold_macro_daily_weekday_noon","gold_macro_weekly_sunday","market_risk_weekly_sunday"], kinds: ["gold_macro_daily_noon","gold_macro_weekly","market_risk_weekly"], evidence: ["weekly","noon"], model: "市场风险周报按观测规则生成，其余研究使用已配置模型。", href: "/reports",
  },
  {
    id: "quotes", title: "黄金现货", summary: "Twelve Data · XAUUSD", col: 0, row: 1, from: [],
    source: "Twelve Data 的 XAU/USD 复合场外现货报价", steps: ["核对品种、报价源和周期", "区分休市参考和可用交易时段"],
    output: "5 分钟、15 分钟、1 小时和 4 小时现货数据。日线另由盘前采集。", href: market,
  },
  {
    id: "bars", title: "行情采集与补缺", summary: "分周期校验 · 缺口回补", col: 1, row: 1, from: ["quotes"],
    source: "现货分时序列和历史缺口记录",
    time: "纽约交易时段每刻钟第 1 分 30 秒，另有四个盘前加采点。历史核对每小时 03:45。",
    steps: ["按交易日历、周期及配额选择请求", "仅接收已收盘数据并按时间去重入库", "检索历史缺口，按来源和周期核对补采"],
    output: "可追溯的现货行情、前收比较与数据可用性。", clocks: ["finance-agent-market-refresh.timer","finance-agent-market-history-recovery.timer"],
    kinds: ["warehouse:candles"], evidence: ["market"], href: "/market-monitor?chart=candlestick#market-cross-asset",
  },
  {
    id: "structure", title: "价格结构", summary: "多周期收盘与失效条件", col: 2, row: 1, from: ["bars"],
    source: "具有时间和来源资格的现货蜡烛线",
    steps: ["按周期对齐收盘时间，保留断点", "识别结构事件、保护位和收复条件", "可选研究解读与策略资格分离"],
    output: "价格结构与观察条件。未确认的突破不作为执行信号。", model: "结构识别为规则计算，事件文字解读可单独调用模型。", href: "/strategy",
  },
  {
    id: "plan", title: "盘中计划", summary: "亚洲 · 欧洲 · 纽约", col: 3, row: 1, from: ["structure","walls","factors"],
    source: "现货结构、宏观基线、已核验期权参考和上一批计划",
    time: "工作日亚洲 08:30、纽约前 20:00。欧洲前为芝加哥工作日 00:25，晨间复核为 10:25。",
    steps: ["按时段冻结输入并审核价格与期权时点", "判断观察、等待或禁止执行的条件", "按同一策略日复核，不用新行情回填旧计划"],
    output: "各时段决策卡、机会与不交易原因。", clocks: ["intraday_asia_open_schedule","intraday_europe_pre_schedule","intraday_ny_pre_schedule","intraday_ny_morning_review_schedule"], evidence:["strategy"], href: "/strategy",
  },
  {
    id: "sim", title: "模拟与复盘", summary: "收盘巡检 · 模拟账本", col: 4, row: 1, from: ["plan"],
    source: "冻结计划、已收盘行情、模拟持仓与人工记录", time: "现货定时采集后由本机启动器巡检。独立传感器状态另列。",
    steps: ["巡检候选机会与模拟止盈止损条件", "核对记录与所属策略日", "保留策略建议、人工决定和模拟成交的区别"],
    output: "模拟记录、复盘结果和证据缺口。", clocks:["intraday_bar_close_sensor"], evidence:["paper"], href:"/strategy",
  },
  {
    id:"cme", title:"CME 公报", summary:"PG64 期权 · PG62 期货", col:0,row:2,from:[],
    source:"CME Daily Bulletin 的金属期权表与期货结算表",
    steps:["从官方原件提取交易日和版次","初版与终版按内容摘要分别保留"],output:"带交易日、版本和摘要的公报原件登记。",href:option,
  },
  {
    id:"settle",title:"公报解析与对账",summary:"到期月 · 行权价 · 持仓",col:1,row:2,from:["cme"],
    source:"PG64 的 OG 明细与汇总，PG62 的同日期货结算",
    time:"芝加哥工作日 00:15、01:15、10:15、11:15。北京时间随夏冬令切换。",
    steps:["核对文件日期、期权品种和版次，保留行权价范围及排除原因","核对分月持仓合计，匹配期货参考合约","处理结束后的结算、结构和正文任务仍须各自验证输入"],
    output:"分月持仓、对账证据和近月结算。",clocks:["finance-agent-cme-refresh.timer"],kinds:["warehouse:cme-options"],evidence:["bulletin"],href:option,
  },
  {
    id:"walls",title:"期权结构",summary:"持仓墙 · 波动率 · 暴露",col:2,row:2,from:["settle"],
    source:"已对账的 OG 持仓、期限、结算和波动率输入",
    steps:["核验选中到期月的覆盖","按期货坐标计算结构、集中度和风险暴露","分开记录缺失、初步与正式版本"],
    output:"期权结构、参考位和质量状态。GC 期货价位不直接替代现货。",evidence:["options"],href:option,
  },
  {
    id:"optionText",title:"期权研究",summary:"近月与次月 · 结构解读",col:3,row:2,from:["settle"],
    source:"公报窗口完成后的已核验结算与两个月份的计算结果",
    steps:["确认可用于研究的公报与结算版本","解释结构、期限差异和观察条件","复核正文引用和数字，未过关时保留原因"],
    output:"独立的期权结构研究稿。与盘前研判并行，不能替代宏观结论。",model:"期权分析师按已提供的证据写作。",evidence:["options_report"],href:"/reports",
  },
  {
    id:"optionPage",title:"期权专题与报告",summary:"分月证据 · 版本追溯",col:4,row:2,from:["walls","optionText"],
    source:"结构结果与研究报告的独立登记记录",steps:["按交易日和版本定位结果","标注初版、终版、历史参考或数据缺口"],output:"CME 期权专题与报告中心。",href:option,
  },
  {
    id:"wire",title:"新闻与政策",summary:"路透 · GDELT · 官方公告",col:0,row:3,from:[],
    source:"新闻发现源、Google 新闻、路透、联储公告和宏观日历",
    steps:["核实原发机构、时间与可访问来源","转载与独立来源分开"],output:"带来源与时间的新闻候选、官方事件。",href:news,
  },
  {
    id:"collectNews",title:"新闻采集",summary:"增量抓取 · 转载去重",col:1,row:3,from:["wire"],
    source:"各新闻发现源、上次采集检查点",time:"北京时间每天 00、04、08、12、16、20 点。盘前另有新闻分支。",
    steps:["按查询组采集，核对时间、来源及已有记录","处理重复报道和失效链接","写入新闻和各来源诊断，保留部分成功状态"],output:"新闻批次与采集覆盖。",clocks:["news_refresh_4h"],kinds:["news_refresh","warehouse:news-items"],evidence:["news"],href:news,
  },
  {
    id:"events",title:"事件与政策核验",summary:"事实核对 · 定价反应",col:2,row:3,from:["collectNews"],
    source:"候选新闻、事件日历、FOMC 官方文件及事件前后可用市场观测",
    time:"新闻批次内加工。FOMC 每 5 分钟检查触发条件，跳过时不生成报告。",
    steps:["形成事件候选并识别来源独立性","拆分已经确认的事实与待核风险","按可比观察窗口检查市场反应，独立检查 FOMC 发布窗口"],
    output:"事件影响、市场反应与后续观察条件。",clocks:["fomc_brief_watch"],kinds:["warehouse:news-events","warehouse:news-triggers"],href:"/event-flow",
  },
  {
    id:"flash",title:"黄金快讯编辑",summary:"相关性 · 传导 · 验证",col:3,row:3,from:["events"],
    source:"独立新闻批次的候选文章、去重证据和已收盘价格",
    steps:["筛出能改变黄金判断的事件","解释影响渠道，保留反向证据和下一验证","按原始条目核验引用并登记编辑状态"],
    output:"中文黄金快讯及其可验证来源。",model:"启用编辑时调用模型，关闭或不可用时由规则分支生成并保留状态。",evidence:["flash"],href:news,
  },
  {
    id:"eventPage",title:"事件工作台",summary:"事件流 · 日历 · 后续跟踪",col:4,row:3,from:["flash","events"],
    source:"事件快照、快讯与官方日历",steps:["按研究时点定位批次","在事件专题核对市场反应与新进展"],output:"事件时间线与首页事件摘要。",href:"/event-flow",
  },
  {
    id:"checks",title:"来源与作业状态",summary:"运行记录 · 采集回执",col:0,row:4,from:[],
    source:"Dagster、系统定时器、数据源与产物登记",steps:["区分计划、执行和落库结果","保留独立时钟和来源身份"],output:"运行、时效和完整性检查依据。",href:data,
  },
  {
    id:"health",title:"质量与时效监控",summary:"新鲜度 · 失败与缺口",col:1,row:4,from:["checks"],
    source:"来源健康、仓库观测及最新入库记录",time:"工作日 08:15 数据质量检查，每天 10:05 来源快照，每小时整点和半点检查仓库。系统监控另看定时器实际状态。",
    steps:["核对官方应到时点","检查可用、陈旧与缺失","保存每日巡检证据，历史缺失不借今天的数据"],
    output:"来源快照、仓库时效和巡检说明。",clocks:["data_quality_monitor_daily","source-health-snapshot.timer","warehouse-freshness.timer","finance-agent-system-monitor.timer"],kinds:["data_quality_monitor"],href:ops,
  },
  {
    id:"archive",title:"历史版本与快照",summary:"输入版本 · 报告身份",col:2,row:4,from:[],
    source:"不可变的研究输入、报告编号与原始研究截止时点",steps:["确认运行、快照、截止时间匹配","只取该版本可见的证据"],output:"可用于复核和手动再分析的历史材料。",href:"/reports",
  },
  {
    id:"manual",title:"手动再分析",summary:"按需触发 · 独立批次",col:3,row:4,from:["archive"],
    source:"人工指定的原始研究快照",time:"手动触发。与早报的定时执行分开统计。",
    steps:["绑定指定版本","针对争议和数据复核意见修订","独立保存复核、归档或受阻状态"],output:"修订后的候选版本和复核记录。",kinds:["gold_macro_daily_manual"],model:"按任务需要进行主笔、修订或审查。",href:"/reports",
  },
  {
    id:"close",title:"日结与归档",summary:"按窗口检查 · 登记版本",col:4,row:4,from:["archive"],
    source:"收盘窗口、当日研究基线、符合条件的市场材料",time:"工作日每小时 05 分扫描交付窗口，20:00 起检查日结资格。",
    steps:["核对工作日、截止窗口和既有回执","仅对符合条件的日期生成结算或补报","按报告身份保存历史版本"],output:"晚间日结、未到期或阻断原因。",clocks:["finance-agent-gold-daily-close@"],evidence:["evening"],href:"/reports",
  },
];

export const dormant: Record<string,string> = {
  automation_event_sla: "事件时效巡检", automation_hourly: "小时自动编排", automation_notification_retry: "通知重试",
  automation_pre_analysis: "分析前准备", binance_gold_perp_1m: "Binance 黄金永续", bybit_gold_perp_hourly: "Bybit 黄金永续",
  cme_fed_funds_settlement: "联邦基金期货结算", daily_afternoon_analysis: "午后分析", fedwatch_free: "降息概率采集",
  warehouse_maintenance: "仓库维护", xauusd_shadow_summary_daily: "影子评估日报", intraday_bar_close_sensor: "收盘巡检传感器",
};
