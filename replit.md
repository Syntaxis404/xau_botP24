# XAU Bot — XAUUSD Trading Bot

A fully automated XAUUSD (Gold) signal analysis and trading bot with a live React dashboard.

## Run & Operate

- `artifacts/dashboard: web` — React dashboard (port 23183), shows live bot status at `/`
- `artifacts/api-server: API Server` — TypeScript API server (port 8080), bridges Python state files to the dashboard
- `XAU Bot (Python)` — Supervisor + watchdog (start via Replit workflow or `cd python-app && python supervisor.py`)
- `pnpm run typecheck` — full typecheck across all packages
- `pnpm --filter @workspace/api-spec run codegen` — regenerate API hooks and Zod schemas

## Stack

- **Python bot**: pandas, numpy, requests, pytz, python-dotenv, watchdog — located in `python-app/`
- **API server**: Express 5, TypeScript — located in `artifacts/api-server/`
- **Dashboard**: React + Vite + TailwindCSS + Recharts — located in `artifacts/dashboard/`
- **State/comms**: Python writes JSON files to `python-app/trades/`; TypeScript reads them

## Where things live

- `python-app/` — Python trading bot source (main.py, strategies/, indicators, MT5 connector, etc.)
- `python-app/trades/` — Runtime state JSON files shared between Python bot and API server
- `artifacts/api-server/src/routes/` — Express API routes that read from Python's JSON state files
- `artifacts/dashboard/src/` — React dashboard components and pages
- `lib/api-spec/openapi.yaml` — OpenAPI spec (source of truth for API contracts)

## Architecture decisions

- Python bot writes state to JSON files in `python-app/trades/`; Node.js API reads those files — no shared database
- The API server acts as a bridge/adapter layer between the Python bot and the React dashboard
- Dashboard polls the API server on short intervals to show live bot status
- MT5 (MetaTrader 5) integration is optional — bot runs in paper trading mode if MT5 is unavailable
- Telegram alerts are optional — configured via environment variables

## Product

- Live dashboard showing XAUUSD bot status, signals, trades, analytics, AI calibration, adaptive optimization, and more
- Support for multiple trading strategies (trend following, mean reversion, breakout momentum)
- Professional backtesting and forward testing panels
- MT5 integration for live trading (optional)
- Telegram bot for remote control and alerts (optional)

## Configuration

Copy `.env.example` to `.env` and fill in your credentials:
- `TWELVEDATA_API_KEY` — market data (primary, required)
- `ALPHAVANTAGE_API_KEY` — market data fallback
- `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` — Telegram alerts (optional)
- `MT5_LOGIN` + `MT5_PASSWORD` + `MT5_SERVER` — MetaTrader 5 (optional, Windows only)

## User preferences

- Project is a Python-based XAUUSD trading bot with a Node.js API bridge and React dashboard
- Do not add a database — state is stored in JSON files in `python-app/trades/`

## Gotchas

- The Python bot runs via `cd python-app && python supervisor.py` — supervisor spawns watchdog.py, watchdog runs main.py
- `supervisor.py` is the Replit workflow entry point; it restarts the watchdog on crashes with exponential backoff
- Never run main.py directly in production — always go through supervisor.py
- The API server routes read JSON from `../../python-app/trades/` relative to the server CWD
- MT5 integration only works on Windows with MetaTrader 5 installed — runs in simulation mode elsewhere
- Always run `pnpm install` after adding new npm dependencies
- Run `pip install -r python-app/requirements.txt` to install Python deps

## Pointers

- See the `pnpm-workspace` skill for workspace structure, TypeScript setup, and package details
