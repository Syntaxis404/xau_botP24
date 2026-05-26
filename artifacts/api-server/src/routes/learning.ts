import { Router, type IRouter } from "express";
import fs from "fs";
import path from "path";

const router: IRouter = Router();
const BOT_DIR = path.resolve(process.cwd(), "../../python-app");

function readJson<T = Record<string, unknown>>(file: string): T | null {
  try {
    return JSON.parse(fs.readFileSync(file, "utf-8")) as T;
  } catch {
    return null;
  }
}

function readJsonl<T = Record<string, unknown>>(
  file: string,
  tail: number,
): T[] {
  if (!fs.existsSync(file)) return [];
  try {
    const content = fs.readFileSync(file, "utf-8");
    const lines = content.trim().split("\n").filter(Boolean);
    const slice = lines.slice(-tail);
    return slice
      .map((l) => {
        try {
          return JSON.parse(l) as T;
        } catch {
          return null;
        }
      })
      .filter(Boolean) as T[];
  } catch {
    return [];
  }
}

// ── GET /learning/state ────────────────────────────────────────────────────
// Current learning engine analysis: patterns, insights, suggestions.
router.get("/learning/state", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "learning_state.json");
  const data = readJson(file);
  if (!data) return res.json({ available: false });
  return res.json({ available: true, ...data });
});

// ── GET /learning/memory ───────────────────────────────────────────────────
// Recent entries from the trade memory JSONL database.
// Query: ?n=50 (default 50, max 500) &type=closed|opened|signal_only
router.get("/learning/memory", (req, res) => {
  const n = Math.min(parseInt(String(req.query["n"] ?? "50"), 10) || 50, 500);
  const typeFilter = String(req.query["type"] ?? "");
  const file = path.join(BOT_DIR, "trades", "trade_memory.jsonl");
  let records = readJsonl<Record<string, unknown>>(file, n * 3); // read extra to allow filtering

  if (typeFilter) {
    records = records.filter((r) => r["record_type"] === typeFilter);
  }
  // Return newest first
  records = records.reverse().slice(0, n);

  return res.json({ count: records.length, records });
});

// ── GET /learning/memory/index ─────────────────────────────────────────────
// Aggregate stats index rebuilt from trade_memory.jsonl.
router.get("/learning/memory/index", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "trade_memory_index.json");
  const data = readJson(file);
  if (!data) return res.json({ available: false });
  return res.json({ available: true, ...data });
});

// ── GET /learning/analytics ────────────────────────────────────────────────
// Combined analytics: learning state + memory index + weights.
router.get("/learning/analytics", (_req, res) => {
  const learningFile = path.join(BOT_DIR, "trades", "learning_state.json");
  const indexFile    = path.join(BOT_DIR, "trades", "trade_memory_index.json");
  const weightsFile  = path.join(BOT_DIR, "trades", "adaptive_weights.json");
  const gradeFile    = path.join(BOT_DIR, "trades", "quality_grades.json");
  const calFile      = path.join(BOT_DIR, "trades", "confidence_calibration.json");
  const filterFile   = path.join(BOT_DIR, "trades", "filter_evolution.json");

  return res.json({
    available:    true,
    learning:     readJson(learningFile),
    memory_index: readJson(indexFile),
    weights:      readJson(weightsFile),
    grades:       readJson(gradeFile),
    calibration:  readJson(calFile),
    filters:      readJson(filterFile),
    snapshot_at:  new Date().toISOString(),
  });
});

// ── GET /learning/quality ──────────────────────────────────────────────────
// Operation quality grading stats and recent grades.
router.get("/learning/quality", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "quality_grades.json");
  const data = readJson(file);
  if (!data) return res.json({ available: false });
  return res.json({ available: true, ...data });
});

// ── GET /learning/calibration ──────────────────────────────────────────────
// Confidence score calibration: predicted vs actual win rates by bucket.
router.get("/learning/calibration", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "confidence_calibration.json");
  const data = readJson(file);
  if (!data) return res.json({ available: false });
  return res.json({ available: true, ...data });
});

// ── GET /learning/filters ──────────────────────────────────────────────────
// Current evolved filter thresholds vs. defaults.
router.get("/learning/filters", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "filter_evolution.json");
  const data = readJson(file);
  if (!data) return res.json({ available: false });
  return res.json({ available: true, ...data });
});

// ── GET /learning/weights ──────────────────────────────────────────────────
// Adaptive strategy weights.
router.get("/learning/weights", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "adaptive_weights.json");
  const data = readJson(file);
  if (!data) return res.json({ available: false });
  return res.json({ available: true, ...data });
});

// ── GET /learning/insights ─────────────────────────────────────────────────
// Most recent insights + worst conditions + regime-strategy map.
router.get("/learning/insights", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "learning_state.json");
  const data = readJson<{
    insights?: string[];
    worst_conditions?: string[];
    regime_strategy_map?: Record<string, unknown>;
    best_hours?: unknown[];
    filter_suggestions?: Record<string, unknown>;
    weight_signals?: Record<string, unknown>;
    summary?: Record<string, unknown>;
  }>(file);
  if (!data) return res.json({ available: false });
  return res.json({
    available:           true,
    insights:            data.insights            ?? [],
    worst_conditions:    data.worst_conditions    ?? [],
    regime_strategy_map: data.regime_strategy_map ?? {},
    best_hours:          data.best_hours          ?? [],
    filter_suggestions:  data.filter_suggestions  ?? {},
    weight_signals:      data.weight_signals       ?? {},
    summary:             data.summary             ?? {},
  });
});

// ── GET /learning/winrate-evolution ───────────────────────────────────────
// Rolling win-rate over time (from trade_memory, computes on-the-fly).
// Query: ?window=20 (rolling window size, default 20)
router.get("/learning/winrate-evolution", (req, res) => {
  const window = Math.min(
    Math.max(parseInt(String(req.query["window"] ?? "20"), 10) || 20, 5),
    100,
  );
  const file    = path.join(BOT_DIR, "trades", "trade_memory.jsonl");
  const all     = readJsonl<Record<string, unknown>>(file, 2000);

  // Build list of closed trades (opened records that have a result)
  const opens   = all.filter((r) => r["record_type"] === "opened" && r["result"] !== null && r["result"] !== undefined);
  const patches = new Map<string, Record<string, unknown>>();
  for (const r of all.filter((r) => r["record_type"] === "closed")) {
    patches.set(String(r["parent_id"] ?? ""), r);
  }

  type TradePoint = { ts: string; result: string; strategy?: string; session?: string; score?: number };
  const points: TradePoint[] = [];
  for (const o of opens) {
    const patch = patches.get(String(o["id"] ?? ""));
    const result = String(patch?.["result"] ?? o["result"] ?? "");
    if (!result) continue;
    points.push({
      ts:       String(o["opened_at"] ?? ""),
      result,
      strategy: String(o["strategy"] ?? ""),
      session:  String(o["session"] ?? ""),
      score:    typeof o["score"] === "number" ? o["score"] : undefined,
    });
  }

  // Sort by timestamp
  points.sort((a, b) => a.ts.localeCompare(b.ts));

  // Compute rolling win rate
  const evolution = points.map((p, i) => {
    const slice = points.slice(Math.max(0, i - window + 1), i + 1);
    const wins  = slice.filter((x) => x.result === "WIN").length;
    return {
      ts:          p.ts,
      result:      p.result,
      strategy:    p.strategy,
      session:     p.session,
      score:       p.score,
      rolling_wr:  slice.length > 0 ? Math.round((wins / slice.length) * 1000) / 10 : null,
      trade_index: i + 1,
    };
  });

  return res.json({
    available: evolution.length > 0,
    window,
    total_trades: evolution.length,
    evolution,
  });
});

// ── GET /learning/strategy-performance ────────────────────────────────────
// Per-strategy: win rate over time, P&L, and quality grade distribution.
router.get("/learning/strategy-performance", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "trade_memory.jsonl");
  const all  = readJsonl<Record<string, unknown>>(file, 5000);

  const opens   = all.filter((r) => r["record_type"] === "opened");
  const patches = new Map<string, Record<string, unknown>>();
  for (const r of all.filter((r) => r["record_type"] === "closed")) {
    patches.set(String(r["parent_id"] ?? ""), r);
  }

  type StratStats = { total: number; wins: number; pnl: number; grades: Record<string, number> };
  const byStrat  = new Map<string, StratStats>();

  for (const o of opens) {
    const patch = patches.get(String(o["id"] ?? ""));
    const result = String(patch?.["result"] ?? o["result"] ?? "");
    if (!result) continue;
    const strat = String(o["strategy"] ?? "unknown");
    if (!byStrat.has(strat)) {
      byStrat.set(strat, { total: 0, wins: 0, pnl: 0, grades: {} });
    }
    const s = byStrat.get(strat)!;
    s.total++;
    if (result === "WIN") s.wins++;
    s.pnl += Number(patch?.["pnl_usd"] ?? o["pnl_usd"] ?? 0);
    const grade = String(patch?.["quality_grade"] ?? o["quality_grade"] ?? "ungraded");
    s.grades[grade] = (s.grades[grade] ?? 0) + 1;
  }

  const strategies = Array.from(byStrat.entries()).map(([name, s]) => ({
    name,
    total: s.total,
    wins:  s.wins,
    losses: s.total - s.wins,
    win_rate: s.total > 0 ? Math.round((s.wins / s.total) * 1000) / 10 : null,
    pnl_usd:  Math.round(s.pnl * 100) / 100,
    grade_distribution: s.grades,
  }));

  strategies.sort((a, b) => (b.win_rate ?? 0) - (a.win_rate ?? 0));

  return res.json({ available: strategies.length > 0, strategies });
});

export default router;
