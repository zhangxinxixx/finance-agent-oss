# Changelog · 发布记录

## [0.1.0](https://github.com/zhangxinxixx/finance-agent-oss/releases/tag/v0.1.0) · 2026-12-16

### First public release

Finance Agent 0.1.0 brings macro research, COMEX gold options analysis and simulated strategy review into one locally hosted application.

- **Research and reporting.** Review economic events, real yields, the dollar and fund positioning. Open a saved report to inspect the inputs and source references for that edition.
- **Options analysis.** Compare open interest and volume by expiry and strike. Distinguish preliminary and final bulletins and check monthly totals against the underlying rows.
- **Local deployment.** Launch the React workbench and FastAPI on a single port with a dedicated PostgreSQL database. The database starts empty. Market feeds, language models and schedulers require separate configuration.
- **Reproducible example.** Parse a synthetic PG64 bulletin into 1,963 detail rows and four summaries without accessing a live data provider.

### 首个公开版本

Finance Agent 0.1.0 将黄金宏观研究、COMEX 黄金期权分析与策略模拟复盘整合到可在本地部署的工作台中。

- **研究与报告**　对照经济事件、实际利率、美元与资金持仓，按报告版次回查输入数据和来源。
- **期权分析**　按到期月和行权价比较持仓量与成交量，区分初步公报和终版公报，逐项核对明细与月度合计。
- **本地部署**　通过同一端口访问 React 工作台和 FastAPI，使用独立的 PostgreSQL 空库。行情源、语言模型和调度服务需单独配置。
- **可复现示例**　无需访问实时行情服务，即可将合成的 PG64 公报解析为 1,963 条明细和 4 组汇总。
