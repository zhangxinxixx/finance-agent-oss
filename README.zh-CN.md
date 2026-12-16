# Finance Agent

[English](README.md) · **简体中文** · [快速启动](#快速启动) · [公报解析示例](#公报解析示例) · [系统架构](#系统架构) · [发布记录](CHANGELOG.md)

[![CI](https://github.com/zhangxinxixx/finance-agent-oss/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/zhangxinxixx/finance-agent-oss/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/zhangxinxixx/finance-agent-oss)](https://github.com/zhangxinxixx/finance-agent-oss/releases/latest)
[![License](https://img.shields.io/badge/License-MIT-16705c)](LICENSE)

**Finance Agent 是一套可在本地部署的黄金投研平台。** 宏观与衍生品研究人员可以将现货黄金（XAUUSD）、COMEX 黄金期货（GC）和黄金期权（OG）的行情与美国经济数据、货币政策事件和资金持仓对照分析。

平台按研报的截止时间保存数据快照。复盘时，可以回查**当时可用的数据、引用的公报版次和判断依据**，再与后续行情对照。刷新行情不会改写原报告。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/options-synthetic.png">
  <img src="docs/images/options-synthetic-light.png" alt="CME 黄金期权工作台，按到期月和行权价展示看涨、看跌持仓及其变化">
</picture>

*图 1　黄金期权持仓分布（合成演示数据）。上方的 539,313 张覆盖两个到期月的全部行权价。柱状图只显示以 4,200 美元/盎司为中心、上下各 200 美元的区间。*

## 研究流程

以复盘一次美联储利率决议为例。先确定事件发布时间，再对照黄金、美元和实际利率的变化。随后检查当时已经公布的资金持仓和期权数据，最后回到原版报告，核对哪些证据支持判断、哪些条件会使判断失效。

| 研究环节 | 工作台入口 | 核对内容 |
| --- | --- | --- |
| 事件与宏观 | [事件与情报](http://127.0.0.1:8765/event-flow) · [宏观利率](http://127.0.0.1:8765/rates-dollar) | 经济数据发布时间、政策预期、实际利率与美元的观测时点 |
| 行情与持仓 | [行情](http://127.0.0.1:8765/market-monitor) | 跨资产走势、黄金订单流、GLD 基金持仓和 CFTC 持仓报告的统计日期 |
| 期权结构 | [CME 期权](http://127.0.0.1:8765/cme-options) | 初步与终版公报、到期月范围、逐档持仓与成交量、月度合计核验 |
| 研判与溯源 | [综合分析](http://127.0.0.1:8765/dashboard/analysis) · [报告](http://127.0.0.1:8765/reports) | 宏观日报、周报与日内研究的主要驱动、竞争解释、数据缺口和同版证据 |
| 模拟复盘 | [策略](http://127.0.0.1:8765/strategy) | 原计划的触发条件、失效条件、模拟执行记录与后续表现 |

### 数据与模型的分工

期权持仓量和成交量来自公报。隐含波动率（IV）与 Gamma 敞口（GEX）属于模型估算，其中带方向的 GEX 依赖仓位假设，无法据此确认做市商的真实头寸。

配置语言模型后，系统可辅助撰写和复核研报。数值计算、数据对账与发布资格由后端程序判定。

## 快速启动

工作台采用简体中文桌面界面。首次启动会创建独立空库，无需 API 密钥、模型账号、Redis 或外部调度服务。**首次打开时，行情、持仓和报告为空。** 截图来自独立的演示环境，接入数据并运行对应任务后才能在本机看到自己的结果。

在 Linux 或 WSL2 上使用普通用户，准备 Git、[uv](https://docs.astral.sh/uv/)、Node.js 22、pnpm 10.33.2 和 PostgreSQL 16 服务端工具。Ubuntu 24.04 可安装 `postgresql-16` 和 `libpq-dev`，并确认 `pg_config --bindir` 返回的目录包含 `initdb` 和 `pg_ctl`。

```bash
git clone https://github.com/zhangxinxixx/finance-agent-oss.git
cd finance-agent-oss
./scripts/quickstart.sh
```

脚本会按需下载 Python 3.11、安装锁定版本的依赖、构建前端并初始化数据库。首次安装需要联网。

- 打开[黄金市场总览](http://127.0.0.1:8765/dashboard)。[就绪检查](http://127.0.0.1:8765/ready)返回 `ready` 表示数据库已就绪，接口说明见 [API 文档](http://127.0.0.1:8765/docs)。
- 按 Ctrl+C 停止应用和数据库。再次启动会复用 `.quickstart/` 中的本地数据。端口冲突时可用 `PORT=8877 ./scripts/quickstart.sh`，并相应修改访问地址。
- 快速启动不会自动采集、连接个人模型账号或启动定时任务。接入自己的数据源请参考[开发与配置](#开发与配置)。

## 公报解析示例

只需 Git 和 uv 即可试用解析器。在公开仓库根目录运行以下命令，读取[合成的 PG64 黄金期权公报](tests/fixtures/cme_repository/README.md)，在临时目录生成 JSON 和 CSV。首次获取 Python 和 PyMuPDF 需要网络，解析过程无需行情服务或数据库。

```bash
uv run --no-project --python 3.11 --with pymupdf==1.27.2.3 \
  python scripts/parse_cme_pdf.py \
  --pdf tests/fixtures/cme_repository/Section64_Metals_Option_Products_2026-05-06.pdf \
  --product OG --expiries JUN26,JUL26 --out-dir "$(mktemp -d)"
```

终端会打印输出路径。预期结果为 **1,963 条明细、4 组汇总**，分别对应 6 月和 7 月的看涨与看跌合约。

在 JSON 的 `detail_rows` 中找到 `JUN26`、`CALL`、行权价 `4700` 的记录。该合约的电子盘成交量为 2 张，场内公开喊价成交量为 0 张，私下协商交易量（PNT）为 100 张，合计 **102 张**。这 100 张大宗交易（Block）已计入 PNT，再加一次就会重复计算。可在 `notes.monthly_total_reconciliation` 查看明细与公报合计的核验结果。

这份样本标记为初步公报（`PRELIM`），与图 1 的演示数据独立。解析命令只输出文件，不会向工作台写入报告。

## 系统架构

![从采集和核验、原始文件与 PostgreSQL 存储、研究分析到 FastAPI 和 React 工作台的数据流](docs/images/architecture.svg)

[采集器](apps/collectors/)和[解析器](apps/parsers/)记录来源、观测时间与原始文件。后端将结构化事实写入 PostgreSQL，由[特征计算](apps/features/)和[分析引擎](apps/analysis/)生成研究快照与报告。[FastAPI](apps/api/) 提供查询接口，[React 工作台](apps/frontend-web/)读取已生成的结果。打开研究页不会触发采集或模型调用。

<details>
<summary>查看任务依赖图与数据排查入口</summary>

![调度与 DAG 页面展示从数据来源、采集入库、加工核验到研究交付的依赖关系](docs/images/task-map.png)

在[数据接入](http://127.0.0.1:8765/data-ingestion)检查数据日期与可用性，再到[调度与 DAG](http://127.0.0.1:8765/scheduler)定位中断的任务。独立启动时未接入 Dagster 和系统定时器，相关状态会显示为不可用。

</details>

## 开发与配置

如需接入数据源，另用一个工作目录，按[环境变量模板](.env.example)设置所需服务。请准备一个由开发账号拥有的空 PostgreSQL 数据库，将连接地址设为环境变量 `DATABASE_URL`。API 启动时会执行迁移，请勿指向生产库。

```bash
uv sync --locked --extra dev
pnpm --dir apps/frontend-web install --frozen-lockfile
uv run --locked --extra dev uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
```

在另一个终端的仓库根目录运行 `pnpm --dir apps/frontend-web dev --host 127.0.0.1`，打开 [Vite 开发入口](http://127.0.0.1:5173)。前端将 API 请求代理到 8000 端口。按需配置数据源凭据，例如 FRED 使用 `FRED_API_KEY`。采集任务、Dagster 调度和模型服务需分别配置。

<details>
<summary>运行自动化测试</summary>

```bash
uv run --locked --extra dev ruff check apps tests
DATABASE_URL=sqlite:///:memory: PYTHON_DOTENV_DISABLED=1 \
  uv run --locked --extra dev pytest -q -m 'not live' tests/analysis tests/runtime
pnpm --dir apps/frontend-web test
pnpm --dir apps/frontend-web build
```

[持续集成](.github/workflows/ci.yml)还会检查 PostgreSQL 迁移、并发写入、报告接口与前端的衔接，以及空库启动和重启。集成测试请使用一次性数据库。

</details>

## 使用边界与许可

本项目用于研究与模拟复盘，不提供投资建议或券商下单功能。请在受信任的本机运行，避免将 API、任务控制入口或凭据暴露到公网。

项目代码采用 [MIT 许可证](LICENSE)。IBM Plex 字体采用 [SIL 开放字体许可证](apps/frontend-web/public/fonts/ibm-plex-sans-sc/OFL-1.1.txt)，另见 [OpenCC 许可说明](docs/grok_bot/OpenCC-LICENSE.txt)。第三方行情和报告适用各自的服务条款，代码许可不包含数据订阅或再分发授权。
