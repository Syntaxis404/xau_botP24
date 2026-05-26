import { Router, type IRouter } from "express";
import fs from "fs";
import path from "path";

const router: IRouter = Router();

const BOT_DIR   = path.resolve(process.cwd(), "../../python-app");
const STATE_FILE = path.join(BOT_DIR, "trades", "microstructure_state.json");

function readJson(file: string): Record<string, unknown> {
  try {
    return JSON.parse(fs.readFileSync(file, "utf-8")) as Record<string, unknown>;
  } catch {
    return {};
  }
}

/**
 * GET /microstructure
 * Returns the full microstructure engine state written by python-app/microstructure.py
 * Falls back to a safe "unavailable" shape when no state file exists yet.
 */
router.get("/microstructure", (req, res) => {
  const state = readJson(STATE_FILE);

  if (Object.keys(state).length === 0) {
    return res.json({
      available:      false,
      enabled:        false,
      hard_block:     false,
      block_reason:   "",
      env_score:      null,
      env_grade:      null,
      env_grade_color:null,
      safety_mode:    null,
      min_confidence: null,
      warnings:       [],
      warning_count:  0,
      spread_baseline:null,
      timestamp_utc:  null,
      details:        null,
    });
  }

  return res.json({ available: true, ...state });
});

/**
 * GET /microstructure/status
 * Lightweight summary for polling (no full details).
 */
router.get("/microstructure/status", (req, res) => {
  const state = readJson(STATE_FILE);

  if (Object.keys(state).length === 0) {
    return res.json({ available: false });
  }

  const details = (state.details as Record<string, unknown>) ?? {};
  const openProtect = (details.open_protect as Record<string, unknown>) ?? {};
  const volShock    = (details.volatility_shock as Record<string, unknown>) ?? {};
  const sweep       = (details.liquidity_sweep as Record<string, unknown>) ?? {};

  return res.json({
    available:         true,
    env_score:         state.env_score,
    env_grade:         state.env_grade,
    env_grade_color:   state.env_grade_color,
    hard_block:        state.hard_block,
    block_reason:      state.block_reason,
    safety_mode:       (state.safety_mode as Record<string, unknown>)?.mode ?? "NORMAL",
    warning_count:     state.warning_count,
    open_protect:      openProtect.active ?? false,
    open_protect_min:  openProtect.remaining_minutes ?? 0,
    vol_shock:         volShock.shock_detected ?? false,
    sweep_detected:    sweep.sweep_detected ?? false,
    timestamp_utc:     state.timestamp_utc,
  });
});

export default router;
