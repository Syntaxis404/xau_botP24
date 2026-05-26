import { Router } from "express";
import fs from "fs";
import path from "path";

const router = Router();

const BOT_DIR = path.resolve(__dirname, "../../../../python-app");
const SM_FILE = path.join(BOT_DIR, "trades/smart_trade_management.json");

function readJson(filePath: string): unknown {
  try {
    if (!fs.existsSync(filePath)) return null;
    return JSON.parse(fs.readFileSync(filePath, "utf8"));
  } catch {
    return null;
  }
}

const DEFAULT: Record<string, unknown> = {
  last_run:              null,
  active_trades:         {},
  trade_count:           0,
  be_active_count:       0,
  trailing_active_count: 0,
  exit_signal_count:     0,
  reversal_alert_count:  0,
  exhaustion_count:      0,
  overall_mode:          "balanced",
  session:               null,
  market_atr:            null,
  market_price:          null,
  trend_strength:        null,
  confidence_score:      null,
  volatility:            null,
  regime:                null,
  _stale:                true,
};

router.get("/trade-management", (_req, res) => {
  const data = readJson(SM_FILE) as Record<string, unknown> | null;

  if (!data || Object.keys(data).length === 0) {
    return res.json(DEFAULT);
  }

  // Check staleness: if last_run is > 15 minutes old
  const lastRun = data.last_run as string | null;
  let stale = false;
  if (lastRun) {
    const ageMs = Date.now() - new Date(lastRun).getTime();
    stale = ageMs > 15 * 60 * 1000;
  } else {
    stale = true;
  }

  return res.json({ ...data, _stale: stale });
});

export default router;
