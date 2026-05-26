import { Router, type IRouter } from "express";
import fs from "fs";
import path from "path";

const router: IRouter = Router();

const BOT_DIR    = path.resolve(process.cwd(), "../../python-app");
const STATE_FILE  = path.join(BOT_DIR, "trades", "entry_quality_state.json");
const WEIGHT_FILE = path.join(BOT_DIR, "trades", "entry_quality_weights.json");

function readJson(file: string): Record<string, unknown> {
  try {
    return JSON.parse(fs.readFileSync(file, "utf-8")) as Record<string, unknown>;
  } catch {
    return {};
  }
}

const FALLBACK = {
  available:      false,
  enabled:        false,
  signal:         null,
  score:          null,
  tier:           null,
  tier_label:     null,
  tier_color:     null,
  hard_block:     false,
  lot_boost:      1.0,
  explanation:    null,
  block_reasons:  [],
  accept_reasons: [],
  factors:        null,
  weights_used:   null,
  timestamp_utc:  null,
};

/**
 * GET /entry-quality
 * Full state including all 15 factor scores.
 */
router.get("/entry-quality", (_req, res) => {
  const state = readJson(STATE_FILE);
  if (Object.keys(state).length === 0) return res.json(FALLBACK);
  return res.json({ available: true, ...state });
});

/**
 * GET /entry-quality/weights
 * Current adaptive factor weights (for dashboard calibration display).
 */
router.get("/entry-quality/weights", (_req, res) => {
  const data = readJson(WEIGHT_FILE);
  if (Object.keys(data).length === 0) {
    return res.json({ available: false, weights: null });
  }
  return res.json({ available: true, ...data });
});

export default router;
