import { Router } from "express";
import fs from "fs";
import path from "path";

const router = Router();

const BOT_DIR = path.resolve(__dirname, "../../../../python-app");
const EI_FILE = path.join(BOT_DIR, "trades/execution_intelligence.json");

function readJson(filePath: string): unknown {
  try {
    if (!fs.existsSync(filePath)) return null;
    return JSON.parse(fs.readFileSync(filePath, "utf8"));
  } catch {
    return null;
  }
}

const DEFAULT = {
  timestamp:           null,
  signal:              null,
  price:               null,
  decision:            "UNKNOWN",
  decision_reason:     "Engine has not run yet",
  execution_score:     null,
  score_grade:         "UNKNOWN",
  lot_factor:          1.0,
  protect_mode_active: false,
  protect_mode_reason: null,
  components: {
    spread:        { score: null, max_score: 25, status: "UNKNOWN", risk_level: "UNKNOWN", detail: "No data", current_spread: null, baseline_spread: null, spread_ratio: null, protect_trigger: false },
    volatility:    { score: null, max_score: 20, risk_level: "UNKNOWN", detail: "No data", atr: null, atr_ratio: null, regime: null, volatility: null, protect_trigger: false },
    tick_velocity: { score: null, max_score: 15, velocity: "UNKNOWN", risk_level: "UNKNOWN", detail: "No data", price_move_pts: null, price_move_atr: null },
    spike_risk:    { score: null, max_score: 15, detected: false, spike_type: null, risk_level: "UNKNOWN", detail: "No data", rsi_extreme: false, gap_detected: false },
    session_risk:  { score: null, max_score: 15, session: null, risk_level: "UNKNOWN", detail: "No data", minutes_from_open: null, minutes_to_close: null, protect_trigger: false, risks: [] },
    latency:       { score: null, max_score: 10, bridge_status: "UNKNOWN", risk_level: "UNKNOWN", detail: "No data", estimated_ms: null, data_age_seconds: null },
  },
  liquidity: {
    liquidity_tier: "UNKNOWN",
    slippage_risk: "UNKNOWN",
    depth_description: "No data available",
    simulated_depth: "UNKNOWN",
  },
  risk_factors:      [],
  recommendations:   ["Engine not yet active — start the bot"],
  market_conditions: { session: null, regime: null, volatility: null, spread_pts: null, atr: null, atr_ratio: null, rsi_5m: null, utc_hour: null },
  _stale:            true,
};

router.get("/execution-intelligence", (_req, res) => {
  const data = readJson(EI_FILE) as Record<string, unknown> | null;

  if (!data || Object.keys(data).length === 0) {
    return res.json(DEFAULT);
  }

  const ts = data.timestamp as string | null;
  let stale = true;
  if (ts) {
    const ageMs = Date.now() - new Date(ts).getTime();
    stale = ageMs > 10 * 60 * 1000; // stale after 10 min
  }

  return res.json({ ...data, _stale: stale });
});

export default router;
