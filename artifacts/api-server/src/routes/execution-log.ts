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

// ── GET /execution-log ────────────────────────────────────────────────────────
// Returns recent execution log entries (executions, rejections, errors).
// Query: ?n=50 (default 50, max 200)
router.get("/execution-log", (req, res) => {
  const n = Math.min(parseInt(String(req.query["n"] ?? "50"), 10) || 50, 200);
  const file = path.join(BOT_DIR, "trades", "execution_log.json");
  const data = readJson<{ entries?: unknown[]; updated_at?: string; total_count?: number }>(file);

  if (!data) {
    return res.json({ available: false, entries: [], total_count: 0 });
  }

  const entries = (data.entries ?? []) as Record<string, unknown>[];
  const recent = entries.slice(-n).reverse();

  return res.json({
    available:   true,
    total_count: data.total_count ?? entries.length,
    updated_at:  data.updated_at,
    count:       recent.length,
    entries:     recent,
  });
});

// ── GET /execution-log/stats ──────────────────────────────────────────────────
// Returns aggregate stats: total executions, rejections, avg slippage, avg latency.
router.get("/execution-log/stats", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "execution_log.json");
  const data = readJson<{ entries?: unknown[] }>(file);
  const entries = (data?.entries ?? []) as Record<string, unknown>[];

  let totalExecutions = 0;
  let totalRejections = 0;
  let totalErrors     = 0;
  const latencies:  number[] = [];
  const slippages:  number[] = [];
  const rejectionReasons: Record<string, number> = {};

  for (const e of entries) {
    const t = String(e["type"] ?? "");
    if (t === "execution") {
      totalExecutions++;
      const lat = Number(e["latency_ms"] ?? 0);
      if (lat > 0) latencies.push(lat);
      const slip = e["slippage_pts"];
      if (typeof slip === "number") slippages.push(slip);
    } else if (t === "rejection") {
      totalRejections++;
      const reasons = (e["rejection_reasons"] as string[] | undefined) ?? [];
      for (const r of reasons) {
        rejectionReasons[r] = (rejectionReasons[r] ?? 0) + 1;
      }
    } else if (t === "error") {
      totalErrors++;
    }
  }

  const avg = (arr: number[]) =>
    arr.length ? Math.round((arr.reduce((a, b) => a + b, 0) / arr.length) * 10) / 10 : null;
  const max = (arr: number[]) => (arr.length ? Math.round(Math.max(...arr) * 10) / 10 : null);

  return res.json({
    available:          entries.length > 0,
    total_entries:      entries.length,
    total_executions:   totalExecutions,
    total_rejections:   totalRejections,
    total_errors:       totalErrors,
    avg_latency_ms:     avg(latencies),
    max_latency_ms:     max(latencies),
    avg_slippage_pts:   avg(slippages),
    max_slippage_pts:   max(slippages),
    rejection_reasons:  rejectionReasons,
  });
});

// ── GET /execution-log/lifecycle ──────────────────────────────────────────────
// Returns recent trade lifecycles from trades/lifecycle_log.json.
// Query: ?n=20 (default 20, max 100)
router.get("/execution-log/lifecycle", (req, res) => {
  const n = Math.min(parseInt(String(req.query["n"] ?? "20"), 10) || 20, 100);
  const file = path.join(BOT_DIR, "trades", "lifecycle_log.json");
  const data = readJson<{ lifecycles?: unknown[]; updated_at?: string; total?: number }>(file);

  if (!data) {
    return res.json({ available: false, lifecycles: [], total: 0 });
  }

  const lifecycles = (data.lifecycles ?? []) as Record<string, unknown>[];
  // Return newest first
  const recent = [...lifecycles].reverse().slice(0, n);

  return res.json({
    available:  true,
    total:      data.total ?? lifecycles.length,
    updated_at: data.updated_at,
    count:      recent.length,
    lifecycles: recent,
  });
});

// ── GET /execution-log/market-monitor ────────────────────────────────────────
// Returns the active or most recent market-open monitoring session.
router.get("/execution-log/market-monitor", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "market_open_monitor.json");
  const data = readJson(file);
  if (!data) {
    return res.json({ available: false });
  }
  return res.json({ available: true, ...data });
});

// ── GET /execution-log/inflight ───────────────────────────────────────────────
// Returns the current in-flight order status (if any).
router.get("/execution-log/inflight", (_req, res) => {
  const file = path.join(BOT_DIR, "trades", "order_inflight.json");
  const data = readJson(file);
  return res.json({
    in_flight: data !== null,
    order:     data ?? null,
  });
});

export default router;
