# Finance Agent

**English** · [简体中文](README.zh-CN.md) · [Quick start](#quick-start) · [Bulletin walkthrough](#bulletin-walkthrough) · [Architecture](#architecture) · [Changelog](CHANGELOG.md)

[![CI](https://github.com/zhangxinxixx/finance-agent-oss/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/zhangxinxixx/finance-agent-oss/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/zhangxinxixx/finance-agent-oss)](https://github.com/zhangxinxixx/finance-agent-oss/releases/latest)
[![License](https://img.shields.io/badge/License-MIT-16705c)](LICENSE)

**Finance Agent is a self-hosted research platform for gold markets.** Macro and derivatives analysts can study spot gold (XAUUSD), COMEX gold futures (GC) and options (OG) alongside US economic releases, monetary policy decisions and investor positioning.

The platform preserves the inputs available at each report’s cutoff. Reopen a report to review **the observations, source editions and calculations behind its conclusions**, then compare them with what happened next. Refreshing market data leaves the original report intact.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/options-synthetic.png">
  <img src="docs/images/options-synthetic-light.png" alt="COMEX gold options workspace showing open interest and changes by strike, expiry and option type">
</picture>

*Figure 1. Gold options workspace with synthetic data. The headline figure of 539,313 contracts covers all strikes across two expiries. The chart shows only strikes within $200 of the $4,200 per ounce reference price.*

## Research workflow

To review a Federal Reserve rate decision, start with the release time. Compare gold, the dollar and real yields around the announcement. Check which positioning reports and options bulletins were available by the research cutoff. Then open the original report to examine the evidence and the conditions that would have changed the analyst’s view.

| Research task | Workspace | What to check |
| --- | --- | --- |
| Establish the timeline | [Events](http://127.0.0.1:8765/event-flow) · [Rates](http://127.0.0.1:8765/rates-dollar) | Release times, policy expectations and observation times for real yields and the dollar |
| Review positioning | [Markets](http://127.0.0.1:8765/market-monitor) | Cross-asset moves, gold order flow, GLD holdings and the reporting dates of CFTC positions |
| Examine the options chain | [CME options](http://127.0.0.1:8765/cme-options) | Preliminary and final bulletins, selected expiries, open interest and volume by strike, and monthly reconciliation |
| Trace a conclusion | [Analysis](http://127.0.0.1:8765/dashboard/analysis) · [Reports](http://127.0.0.1:8765/reports) | Key drivers, competing explanations, missing inputs and the evidence attached to a specific daily, weekly or intraday report |
| Review a simulation | [Strategy](http://127.0.0.1:8765/strategy) | Original triggers, invalidation conditions, simulated execution and subsequent performance |

### Data and model assumptions

Open interest and volume come from the bulletin. Implied volatility (IV) and gamma exposure (GEX) are model estimates. Signed GEX depends on assumptions about positioning and cannot identify actual dealer holdings.

An optional language model can draft and critique reports. Backend code calculates metrics, reconciles source totals and determines publication eligibility.

## Quick start

The desktop interface is in Simplified Chinese. Quick start creates an isolated database and requires no API keys, model account, Redis or external scheduler. **The first launch shows empty market and report views.** The screenshots use a separate demonstration environment. Configure sources and run the corresponding jobs to see your own data.

Use a regular account on Linux or WSL2 with Git, [uv](https://docs.astral.sh/uv/), Node.js 22, pnpm 10.33.2 and PostgreSQL 16 server tools. On Ubuntu 24.04, install `postgresql-16` and `libpq-dev`. Check that `pg_config --bindir` points to a directory containing `initdb` and `pg_ctl`.

```bash
git clone https://github.com/zhangxinxixx/finance-agent-oss.git
cd finance-agent-oss
./scripts/quickstart.sh
```

The first run needs internet access to fetch Python 3.11 if necessary and install the locked dependencies. The script builds the frontend and initializes PostgreSQL.

- Open the [dashboard](http://127.0.0.1:8765/dashboard). The [readiness endpoint](http://127.0.0.1:8765/ready) returns `ready` once the database is available. Browse the [API reference](http://127.0.0.1:8765/docs) for request and response schemas.
- Press Ctrl+C to stop the app and database. The next launch reuses the data in `.quickstart/`. If the port is busy, run `PORT=8877 ./scripts/quickstart.sh` and use port 8877 in the links above.
- Quick start leaves collectors, personal model accounts and scheduled jobs disconnected. See [development and configuration](#development-and-configuration) to connect your own sources.

## Bulletin walkthrough

To try the parser on its own, you only need Git and uv. From the public repository root, run the following command against the [synthetic PG64 gold options bulletin](tests/fixtures/cme_repository/README.md). The first run downloads Python and PyMuPDF as needed. Parsing runs locally without a database or market data subscription.

```bash
uv run --no-project --python 3.11 --with pymupdf==1.27.2.3 \
  python scripts/parse_cme_pdf.py \
  --pdf tests/fixtures/cme_repository/Section64_Metals_Option_Products_2026-05-06.pdf \
  --product OG --expiries JUN26,JUL26 --out-dir "$(mktemp -d)"
```

The command prints the paths to the JSON and CSV files. Expect **1,963 detail rows and four summaries**, one for calls and one for puts in each of the June and July expiries.

In the JSON file, find the `JUN26` `CALL` with a strike of `4700` under `detail_rows`. Total volume is **102 contracts**. Two traded on Globex, none by open outcry and 100 through privately negotiated transactions (PNT). All 100 block contracts are included in PNT, so counting them separately would double-count that volume. Inspect `notes.monthly_total_reconciliation` to see how the detail rows compare with the printed totals.

The sample is a preliminary bulletin (`PRELIM`) and uses a different dataset from Figure 1. The command only writes files. It does not populate the dashboard.

## Architecture

![Data flow from collection and validation to PostgreSQL, research snapshots, the FastAPI service and the React workbench](docs/images/architecture.svg)

[Collectors](apps/collectors/) and [parsers](apps/parsers/) preserve source references, observation times and raw inputs. PostgreSQL stores the structured data. [Feature calculations](apps/features/) and [analysis](apps/analysis/) produce snapshots and reports. [FastAPI](apps/api/) serves stored results to the [React workbench](apps/frontend-web/). Opening a research page does not trigger collection or model calls.

<details>
<summary>Trace a missing input through the task map</summary>

![Task dependencies from source collection and reconciliation through analysis and report delivery](docs/images/task-map.png)

Check observation dates in [Data ingestion](http://127.0.0.1:8765/data-ingestion), then locate the affected job in the [task map](http://127.0.0.1:8765/scheduler). Dagster and system timers appear unavailable when running in isolation.

</details>

## Development and configuration

Use a separate checkout and the [environment template](.env.example) to configure your data providers. Export `DATABASE_URL` with the connection string for an empty PostgreSQL database owned by your development role. The API applies migrations at startup. Keep this database separate from production.

```bash
uv sync --locked --extra dev
pnpm --dir apps/frontend-web install --frozen-lockfile
uv run --locked --extra dev uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, run `pnpm --dir apps/frontend-web dev --host 127.0.0.1` from the repository root and open [Vite](http://127.0.0.1:5173). Vite proxies API requests to port 8000. Configure source credentials as needed, such as `FRED_API_KEY` for FRED. Collection jobs, Dagster schedules and model providers each require separate setup.

<details>
<summary>Run the automated tests</summary>

```bash
uv run --locked --extra dev ruff check apps tests
DATABASE_URL=sqlite:///:memory: PYTHON_DOTENV_DISABLED=1 \
  uv run --locked --extra dev pytest -q -m 'not live' tests/analysis tests/runtime
pnpm --dir apps/frontend-web test
pnpm --dir apps/frontend-web build
```

The [CI workflow](.github/workflows/ci.yml) also tests PostgreSQL migrations, concurrent writes, report API consumers, initial startup and restart. Use disposable databases for integration tests.

</details>

## Scope and licensing

Finance Agent supports research and simulated review. It provides no investment advice or brokerage execution. Run it on a trusted machine and keep the API, task controls and credentials private.

The project code is available under the [MIT License](LICENSE). IBM Plex fonts use the [SIL Open Font License](apps/frontend-web/public/fonts/ibm-plex-sans-sc/OFL-1.1.txt). See also the [OpenCC notice](docs/grok_bot/OpenCC-LICENSE.txt). Third-party feeds and reports remain subject to their providers’ terms. The code license grants no data subscription or redistribution rights.
