# Finance Agent

**面向黄金现货、COMEX 期货与期权的本地研究工作台**

[English](README.md) · [快速启动](#快速启动) · [系统架构](#系统架构) · [发布记录](CHANGELOG.md) · [MIT 许可证](LICENSE)

[![CI](https://github.com/zhangxinxixx/finance-agent-oss/actions/workflows/ci.yml/badge.svg)](https://github.com/zhangxinxixx/finance-agent-oss/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/Python-3.11-326b92)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-426577)

读一份黄金研报时，可以从结论回到当时的证据，核对**市场发生了什么变化、哪些数据支持判断、报告发布时已经知道什么**。系统保留观测时间、快照和报告版次，方便比较不同日期的判断。桌面界面使用简体中文。

![CME 黄金期权工作台，展示合成样本的持仓量分布和关键行权价](docs/images/options-synthetic.png)

*深色主题的期权工作台。浏览器回放使用[合成接口样本](apps/frontend-web/scripts/fixtures/cme-quality-context.json)，图中三个行权价仅用于测试。首次启动时数据库为空。*

## 快速启动

在 Linux 或 WSL2 中使用普通用户运行。需要 Git、[uv](https://docs.astral.sh/uv/)、Node.js 22、pnpm 10.33.2 和 PostgreSQL 16 服务端工具。Ubuntu 24.04 对应的软件包为 `postgresql-16` 和 `libpq-dev`。确认 `pg_config --bindir` 返回的目录里有 `initdb` 和 `pg_ctl`。首次运行会按需下载 Python 3.11、安装锁定的依赖并构建前端。

```bash
git clone https://github.com/zhangxinxixx/finance-agent-oss.git
cd finance-agent-oss
./scripts/quickstart.sh
```

看到 Uvicorn 启动后，打开[黄金市场总览](http://127.0.0.1:8765/dashboard)。可在[就绪检查](http://127.0.0.1:8765/ready)确认数据库状态，也可以浏览[交互式 API 文档](http://127.0.0.1:8765/docs)。若端口被占用，改用 `PORT=8877 ./scripts/quickstart.sh`。

- 前端和 API 只监听本机。脚本使用独立的 PostgreSQL 数据目录和 Unix 套接字，首次启动自动执行 Alembic 迁移。按 Ctrl+C 停止两个进程，数据留在 `.quickstart/`，下次启动继续使用。
- 快速启动无需 API 密钥、共享数据库、Redis、模型或调度器。新库会显示缺失的观测和未接通的调度来源。启动脚本不会自动采集、安排模型调用或下单。
- 如需接入自己的数据，参考[环境变量模板](.env.example)和[开发配置](#开发配置)。请勿向仓库提交凭据。

### 离线跑通一次期权解析

完成安装后，在仓库根目录打开另一个终端执行以下命令。解析器会把合成测试公报转换成 JSON 和 CSV，写入新的临时目录。

```bash
.venv/bin/python scripts/parse_cme_pdf.py \
  --pdf tests/fixtures/cme_repository/Section64_Metals_Option_Products_2026-05-06.pdf \
  --product OG --expiries JUN26,JUL26 --out-dir "$(mktemp -d)"
```

预期得到 **1,963 条明细、4 组汇总**。打开 JSON，可以按两个到期月分别核对看涨、看跌合约。该命令不会写入应用数据库。

## 工作台导览

| 入口 | 可以核对的内容 |
| --- | --- |
| [行情](http://127.0.0.1:8765/market-monitor) | 同期黄金、利率、美元、资金持仓与政策预期，各数据源的观测时点 |
| [研究](http://127.0.0.1:8765/dashboard/analysis) | 宏观驱动、竞争解释、市场风险周报，以及需要改变判断的条件 |
| [CME 期权](http://127.0.0.1:8765/cme-options) | 到期月、行权价、持仓、成交、波动率和公报对账。带符号的 Gamma 是仓位假设下的代理值 |
| [策略](http://127.0.0.1:8765/strategy) | 情景条件、模拟结果和证据缺口 |
| [报告](http://127.0.0.1:8765/reports) | 指定版次的报告、输入快照和来源 |
| [调度与 DAG](http://127.0.0.1:8765/scheduler) | 从采集到交付逐步定位缺失输入或失败任务 |

![浅色主题的任务依赖图，独立启动时未连接外部调度器](docs/images/task-map.png)

## 系统架构

![从数据采集、快照与对账，到 API 和浏览器的系统架构](docs/images/architecture.svg)

采集器记录来源和观测时间，解析及特征任务生成结构化事实。PostgreSQL 保存带版本的结果，文件存储保留原始输入与报告。浏览器从 API 读取已生成的结果，打开研究页不会触发采集。模型解读、确定性指标和报告发布资格分开记录。

## 开发配置

建议另用一个工作目录，准备由开发账号拥有的空 PostgreSQL 数据库。启动 API 前将 SQLAlchemy 连接地址导出为 `DATABASE_URL`。启动时会对该库执行迁移。

```bash
uv sync --locked --extra dev
pnpm --dir apps/frontend-web install --frozen-lockfile
uv run uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
# 在另一个终端中启动前端
pnpm --dir apps/frontend-web dev --host 127.0.0.1
```

Vite 使用 5173 端口，将 API 请求代理到 8000。按需配置数据源，例如 FRED 使用 `FRED_API_KEY`。调度任务和付费模型需要另行配置。

```bash
uv run ruff check apps tests
DATABASE_URL=sqlite:///:memory: PYTHON_DOTENV_DISABLED=1 uv run pytest -q -m 'not live' tests/analysis tests/runtime
pnpm --dir apps/frontend-web test
pnpm --dir apps/frontend-web build
```

[持续集成](.github/workflows/ci.yml)还会检查 PostgreSQL 迁移、并发写入、报告接口与前端的衔接，以及独立启动。集成测试请使用一次性数据库。

## 使用边界与许可

请在受信任的本机使用，避免向公网暴露 API 和任务控制入口。本项目用于研究与模拟复盘，不提供券商交易执行或投资建议。

项目代码采用 [MIT 许可证](LICENSE)。IBM Plex 字体采用 [SIL 开放字体许可证](apps/frontend-web/public/fonts/ibm-plex-sans-sc/OFL-1.1.txt)，另见 [OpenCC 许可说明](docs/grok_bot/OpenCC-LICENSE.txt)。第三方行情和报告仍受各自服务条款约束，代码不附带订阅、数据再分发授权或实时数据集。
