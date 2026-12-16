# Finance Agent

**A local research workbench for spot gold, COMEX futures and options.**

[简体中文](README.zh-CN.md) · [Quick start](#quick-start) · [Architecture](#architecture) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)

[![CI](https://github.com/zhangxinxixx/finance-agent-oss/actions/workflows/ci.yml/badge.svg)](https://github.com/zhangxinxixx/finance-agent-oss/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/Python-3.11-326b92)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-426577)

Finance Agent helps you answer three questions about a gold research report. **What changed? Which observations support the conclusion? What was known at the time?** Follow an observation from the source bulletin or macro release through a dated snapshot to a particular report edition. The desktop interface is in Simplified Chinese.

![CME options workspace showing open interest by strike and key levels on synthetic test data](docs/images/options-synthetic.png)

*Options workspace in dark mode. The browser replay uses [synthetic HTTP responses](apps/frontend-web/scripts/fixtures/cme-quality-context.json). The three strikes are test data. A new installation starts empty.*

## Quick start

Use a regular account on Linux or WSL2 with Git, [uv](https://docs.astral.sh/uv/), Node.js 22, pnpm 10.33.2 and PostgreSQL 16 server tools. On Ubuntu 24.04, the PostgreSQL packages are `postgresql-16` and `libpq-dev`. Check that `pg_config --bindir` points to a directory containing `initdb` and `pg_ctl`. The first run downloads Python 3.11 if needed, installs locked dependencies and builds the web app.

```bash
git clone https://github.com/zhangxinxixx/finance-agent-oss.git
cd finance-agent-oss
./scripts/quickstart.sh
```

Open [the dashboard](http://127.0.0.1:8765/dashboard) when Uvicorn starts. Check [database readiness](http://127.0.0.1:8765/ready) and browse the [API reference](http://127.0.0.1:8765/docs). If the port is busy, use `PORT=8877 ./scripts/quickstart.sh`.

- Quick start serves the web app and API on loopback. It initializes a private PostgreSQL cluster with a Unix socket and applies Alembic migrations. Ctrl+C stops both processes. Local state stays in `.quickstart/` for the next launch.
- No API key, shared database, Redis, model provider or scheduler is required. Empty observations and unavailable schedules are expected. Quick start does not start collectors, schedule model calls or place orders.
- For a configured installation, use [the environment template](.env.example) and [development instructions](#development). Keep credentials out of version control.

### Try the parser offline

After setup, run this in a second terminal from the repository root. It reads the bundled synthetic test bulletin and writes JSON and CSV to a new temporary directory.

```bash
.venv/bin/python scripts/parse_cme_pdf.py \
  --pdf tests/fixtures/cme_repository/Section64_Metals_Option_Products_2026-05-06.pdf \
  --product OG --expiries JUN26,JUL26 --out-dir "$(mktemp -d)"
```

Expect **1,963 detail rows and four summaries**. Compare the two expiries and the call/put totals in the JSON. This command leaves the application database untouched.

## Explore the workbench

| Workspace | What to inspect |
| --- | --- |
| [Market](http://127.0.0.1:8765/market-monitor) | Compare gold with rates, the dollar, positioning and policy expectations. Check the observation time for each series. |
| [Research](http://127.0.0.1:8765/dashboard/analysis) | Trace macro drivers, competing explanations, weekly risk and conditions that would change a view. |
| [CME options](http://127.0.0.1:8765/cme-options) | Inspect the expiry window, strikes, open interest, volume, volatility and reconciliation evidence. Signed gamma is a positioning proxy. |
| [Strategy](http://127.0.0.1:8765/strategy) | Review scenario conditions, simulated outcomes and evidence gaps. |
| [Reports](http://127.0.0.1:8765/reports) | Reopen a saved edition with its own snapshot and source references. |
| [Task map](http://127.0.0.1:8765/scheduler) | Locate a missing input or a failed task along the path from collection to delivery. |

![Task dependency map on a fresh installation with no external schedulers connected](docs/images/task-map.png)

## Architecture

![Finance Agent architecture from source collection through immutable snapshots to the browser](docs/images/architecture.svg)

Collectors preserve source identity and observation time. Parsers and feature jobs produce structured facts. PostgreSQL stores versioned results, while the artifact store retains original inputs and reports. The API serves read models. Opening a research page does not start a collection job. Optional model commentary remains separate from calculated metrics and publication checks.

## Development

Use an empty PostgreSQL database owned by your development role. Export its SQLAlchemy connection URL as `DATABASE_URL` before starting the API. Startup migrates that database. Use a separate checkout from quick start for this configuration.

```bash
uv sync --locked --extra dev
pnpm --dir apps/frontend-web install --frozen-lockfile
uv run uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
# In a second terminal
pnpm --dir apps/frontend-web dev --host 127.0.0.1
```

Vite serves the app on port 5173 and proxies API requests to port 8000. Configure individual data providers only when you use them. For example, FRED reads `FRED_API_KEY`. Schedulers and paid model calls require separate configuration.

```bash
uv run ruff check apps tests
DATABASE_URL=sqlite:///:memory: PYTHON_DOTENV_DISABLED=1 uv run pytest -q -m 'not live' tests/analysis tests/runtime
pnpm --dir apps/frontend-web test
pnpm --dir apps/frontend-web build
```

The [CI workflow](.github/workflows/ci.yml) also exercises PostgreSQL migrations, concurrent writes, report consumers and the quick start. Use a disposable database for integration tests.

## Scope and licensing

Run on a trusted machine. Keep the API and task controls off the public internet. This software is for research and simulated review. It provides no brokerage execution or investment advice.

Project code is distributed under the [MIT License](LICENSE). IBM Plex fonts are bundled under the [SIL Open Font License](apps/frontend-web/public/fonts/ibm-plex-sans-sc/OFL-1.1.txt). See also the [OpenCC notice](docs/grok_bot/OpenCC-LICENSE.txt). Third-party feeds and reports remain subject to their providers' terms. No subscription, redistribution rights or live datasets are included.
