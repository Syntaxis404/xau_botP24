import { Router, type IRouter } from "express";
import { execFile } from "child_process";
import fs from "fs";
import path from "path";

const router: IRouter = Router();
const BOT_DIR         = path.resolve(process.cwd(), "../../python-app");
const RESULT_FILE     = path.join(BOT_DIR, "trades", "pro_backtest_result.json");
const CSV_FILE        = path.join(BOT_DIR, "trades", "pro_backtest_results.csv");

function readJson(file: string): Record<string, unknown> {
  try { return JSON.parse(fs.readFileSync(file, "utf-8")) as Record<string, unknown>; }
  catch { return {}; }
}

// ── GET /api/backtest-pro/result ───────────────────────────────────────────
router.get("/backtest-pro/result", (_req, res) => {
  if (!fs.existsSync(RESULT_FILE)) {
    return res.json({
      status:  "idle",
      message: "No pro backtest run yet. POST /api/backtest-pro/run to start.",
    });
  }
  return res.json(readJson(RESULT_FILE));
});

// ── GET /api/backtest-pro/csv ──────────────────────────────────────────────
router.get("/backtest-pro/csv", (_req, res) => {
  if (!fs.existsSync(CSV_FILE)) {
    return res.status(404).json({ error: "No CSV available yet." });
  }
  res.setHeader("Content-Type", "text/csv");
  res.setHeader("Content-Disposition", "attachment; filename=pro_backtest_results.csv");
  return res.send(fs.readFileSync(CSV_FILE, "utf-8"));
});

// ── POST /api/backtest-pro/run ─────────────────────────────────────────────
// Body (all optional):
//   { interval, period }
router.post("/backtest-pro/run", (req, res) => {
  const body     = (req.body ?? {}) as Record<string, unknown>;
  const interval = typeof body.interval === "string" ? body.interval : "1h";
  const period   = typeof body.period   === "string" ? body.period   : "6mo";

  // Mark as running immediately
  try {
    fs.mkdirSync(path.dirname(RESULT_FILE), { recursive: true });
    fs.writeFileSync(RESULT_FILE, JSON.stringify({
      status:     "running",
      started_at: new Date().toISOString(),
    }, null, 2));
  } catch { /* non-fatal */ }

  // Fire-and-forget the Python runner
  execFile(
    "python3",
    [
      "pro_backtest.py",
      "--interval", interval,
      "--period",   period,
      "--out",      "trades/pro_backtest_result.json",
    ],
    { cwd: BOT_DIR, timeout: 300_000 },
    (err) => {
      if (err) {
        try {
          fs.writeFileSync(RESULT_FILE, JSON.stringify({
            status:       "error",
            error:        err.message,
            completed_at: new Date().toISOString(),
          }, null, 2));
        } catch { /* ignore */ }
      }
    }
  );

  return res.json({
    success:  true,
    message:  "Pro backtest started. Poll GET /api/backtest-pro/result for progress.",
    params:   { interval, period },
  });
});

export default router;
