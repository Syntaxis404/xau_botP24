// ─────────────────────────────────────────────────────────────────────────────
// LiveSignalCenter — professional trading terminal panel.
//
// Shows current signal state, score, filters, rejection reasons,
// and a countdown to the next estimated analysis cycle.
// ─────────────────────────────────────────────────────────────────────────────

import { memo, useEffect, useState } from "react";
import { useShallow } from "zustand/react/shallow";
import { useBotStore } from "@/store/botStore";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import {
  TrendingUp, TrendingDown, Minus, CheckCircle2, XCircle,
  MinusCircle, Timer, Radio, Activity, Wifi,
} from "lucide-react";
import { safePrice, safeNum, safeSpread, safeClamp, isFiniteNum } from "@/lib/fmt";

// ── Countdown to next cycle ───────────────────────────────────────────────────
// Estimates next cycle based on last_cycle_at + configurable interval (default 5 min)

function useCountdown(lastCycleAt: string | null | undefined, intervalMs = 5 * 60 * 1000): string {
  const [label, setLabel] = useState("");

  useEffect(() => {
    if (!lastCycleAt) { setLabel(""); return; }

    const tick = () => {
      try {
        const last  = new Date(lastCycleAt).getTime();
        const next  = last + intervalMs;
        const diff  = next - Date.now();
        if (diff <= 0) { setLabel("any moment"); return; }
        const m = Math.floor(diff / 60_000);
        const s = Math.floor((diff % 60_000) / 1_000);
        setLabel(`${m}m ${s.toString().padStart(2, "0")}s`);
      } catch { setLabel(""); }
    };

    tick();
    const id = setInterval(tick, 1_000);
    return () => clearInterval(id);
  }, [lastCycleAt, intervalMs]);

  return label;
}

// ── Filter row ────────────────────────────────────────────────────────────────

interface FilterEntry {
  label:   string;
  pass:    boolean | null;
  enabled: boolean;
  detail:  string;
}

function TerminalFilterRow({ f }: { f: FilterEntry }) {
  const icon =
    !f.enabled ? <MinusCircle className="w-3.5 h-3.5 text-gray-600" /> :
    f.pass == null ? <MinusCircle className="w-3.5 h-3.5 text-gray-500" /> :
    f.pass ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" /> :
    <XCircle className="w-3.5 h-3.5 text-red-400" />;

  const lineColor =
    !f.enabled ? "text-gray-600" :
    f.pass == null ? "text-gray-500" :
    f.pass ? "text-emerald-400" : "text-red-400";

  const prefix =
    !f.enabled ? "  [OFF]" :
    f.pass == null ? "  [---]" :
    f.pass ? "  [ OK]" : "  [NOK]";

  return (
    <div className="flex items-start gap-2 py-0.5">
      <span className="shrink-0 mt-0.5">{icon}</span>
      <div className="flex-1 min-w-0 font-mono text-[11px]">
        <span className={lineColor}>{prefix} {f.label}</span>
        <span className="text-gray-600"> · {f.detail}</span>
      </div>
    </div>
  );
}

// ── Main component ─────────────────────────────────────────────────────────────

function LiveSignalCenter() {
  const { signalQuality, cycleDecision, runtime, market } =
    useBotStore(useShallow(s => ({
      signalQuality: s.signalQuality,
      cycleDecision: s.cycleDecision,
      runtime:       s.runtime,
      market:        s.market,
    })));

  const countdown = useCountdown(runtime?.last_cycle_at);

  const signal  = cycleDecision?.signal ?? signalQuality?.signal ?? null;
  const score   = cycleDecision?.setup_score ?? signalQuality?.composite_score ?? null;
  const allowed = signalQuality?.allowed ?? null;

  const blockReasons = [
    ...(signalQuality?.block_reasons ?? []),
    ...(cycleDecision?.signal_block_reasons ?? []),
  ].filter((v, i, a) => a.indexOf(v) === i);

  const filters = signalQuality?.filters ?? {};

  const filterList: FilterEntry[] = [
    {
      label:   "M1 Confirmation",
      pass:    filters.m1_confirmation?.pass ?? null,
      enabled: filters.m1_confirmation?.enabled ?? true,
      detail:  filters.m1_confirmation?.detail ?? "no data",
    },
    {
      label:   "EMA Trend Strength",
      pass:    filters.trend_strength?.pass ?? null,
      enabled: filters.trend_strength?.enabled ?? true,
      detail:  filters.trend_strength?.detail ?? "no data",
    },
    {
      label:   "Range Detection",
      pass:    filters.range_detection?.pass ?? null,
      enabled: filters.range_detection?.enabled ?? true,
      detail:  filters.range_detection?.detail ?? "no data",
    },
    {
      label:   "ATR Volatility",
      pass:    filters.volatility?.pass ?? null,
      enabled: filters.volatility?.enabled ?? true,
      detail:  filters.volatility?.detail ?? "no data",
    },
    {
      label:   "Session Priority",
      pass:    filters.session_priority?.enabled ? (filters.session_priority.score >= 50 ? true : false) : null,
      enabled: filters.session_priority?.enabled ?? true,
      detail:  filters.session_priority?.detail ?? "no data",
    },
    {
      label:   "Fake Breakout Shield",
      pass:    filters.fake_breakout?.pass ?? null,
      enabled: filters.fake_breakout?.enabled ?? true,
      detail:  filters.fake_breakout?.detail ?? "no data",
    },
  ];

  const signalColor =
    signal === "BUY"  ? "text-emerald-400" :
    signal === "SELL" ? "text-red-400"      : "text-gray-500";

  const SignalIcon =
    signal === "BUY"  ? TrendingUp  :
    signal === "SELL" ? TrendingDown : Minus;

  const scorePct = safeClamp(score, 0, 100);
  const scoreColor =
    scorePct >= 75 ? "text-emerald-400" :
    scorePct >= 50 ? "text-amber-400"   : "text-red-400";

  const lastCycleTs = runtime?.last_cycle_at
    ? new Date(runtime.last_cycle_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })
    : "--";

  return (
    <Card className="border-border/50 bg-card/50 shadow-none">
      <CardHeader className="pb-2 flex flex-row items-center justify-between">
        <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-2">
          <Radio className="w-3.5 h-3.5 animate-pulse text-emerald-500" />
          Live Signal Center
        </CardTitle>
        <div className={`text-[10px] font-mono text-muted-foreground ${allowed != null ? "block" : "hidden"}`}>
          {allowed
            ? <span className="text-emerald-400">● SIGNAL PASS</span>
            : <span className="text-red-400">● SIGNAL BLOCKED</span>
          }
        </div>
      </CardHeader>

      <CardContent>
        <div className="font-mono text-[11px] space-y-3">

          {/* ── Terminal header ─────────────────────────────────────────────── */}
          <div className="border border-border/30 rounded-md bg-black/30 p-3 space-y-2">

            {/* Signal line */}
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <SignalIcon className={`w-5 h-5 ${signalColor}`} />
                <span className={`text-base font-bold tracking-widest ${signalColor}`}>
                  {signal ?? "NO SIGNAL"}
                </span>
              </div>
              <div className={`${score != null ? "block" : "hidden"}`}>
                <span className={`text-2xl font-bold ${scoreColor}`}>
                  {safeNum(score, 0)}
                </span>
                <span className="text-gray-600">/100</span>
              </div>
            </div>

            {/* Score bar */}
            <div className={`${score != null ? "block" : "hidden"}`}>
              <div className="h-1.5 bg-gray-800 rounded-full overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all ${
                    scorePct >= 75 ? "bg-emerald-500" :
                    scorePct >= 50 ? "bg-amber-500"   : "bg-red-500"
                  }`}
                  style={{ width: `${scorePct}%` }}
                />
              </div>
            </div>

            {/* Decision reason */}
            <div className={`${cycleDecision?.decision ? "block" : "hidden"}`}>
              <span className="text-gray-500">DECISION » </span>
              <span className="text-gray-300">{cycleDecision?.decision}</span>
            </div>

            {/* Rejection reason */}
            <div className={`${cycleDecision?.rejection_reason ? "block" : "hidden"}`}>
              <span className="text-amber-500">REJECT  » </span>
              <span className="text-amber-300/80">{cycleDecision?.rejection_reason}</span>
            </div>

            {/* Market snapshot */}
            <div className="grid grid-cols-4 gap-2 pt-1 border-t border-gray-700/30">
              <div>
                <div className="text-gray-600">PRICE</div>
                <div className="text-white font-bold">{safePrice(market?.price)}</div>
              </div>
              <div>
                <div className="text-gray-600">RSI 5M</div>
                <div className={`font-bold ${
                  safeClamp(market?.rsi_5m, 0, 100) < 30 ? "text-emerald-400" :
                  safeClamp(market?.rsi_5m, 0, 100) > 70 ? "text-red-400" : "text-gray-300"
                }`}>{safeNum(market?.rsi_5m, 1)}</div>
              </div>
              <div>
                <div className="text-gray-600">ATR</div>
                <div className="text-gray-300 font-bold">{safeNum(market?.atr, 2)}</div>
              </div>
              <div>
                <div className="text-gray-600">SPREAD</div>
                <div className={`font-bold ${
                  safeClamp(cycleDecision?.spread_pts, 0, 200) > 40 ? "text-red-400" :
                  safeClamp(cycleDecision?.spread_pts, 0, 200) > 25 ? "text-amber-400" : "text-emerald-400"
                }`}>{safeSpread(cycleDecision?.spread_pts)}</div>
              </div>
            </div>

          </div>

          {/* ── Block reasons ─────────────────────────────────────────────── */}
          <div className={`${blockReasons.length > 0 ? "space-y-1" : "hidden"}`}>
            <div className="text-[10px] uppercase tracking-widest text-red-400/70 mb-1">Block Reasons</div>
            {blockReasons.map((r, i) => (
              <div key={i} className="flex items-center gap-1.5 text-red-400/80">
                <XCircle className="w-3 h-3 shrink-0" />
                <span>{r}</span>
              </div>
            ))}
          </div>

          {/* ── Filter status ─────────────────────────────────────────────── */}
          <div>
            <div className="text-[10px] uppercase tracking-widest text-muted-foreground mb-1.5">
              Filter Status
            </div>
            {filterList.map((f, i) => (
              <TerminalFilterRow key={i} f={f} />
            ))}
          </div>

          {/* ── Footer: timing info ───────────────────────────────────────── */}
          <div className="flex items-center justify-between pt-2 border-t border-border/20 text-gray-600">
            <div className="flex items-center gap-1.5">
              <Activity className="w-3 h-3" />
              <span>Last cycle: {lastCycleTs}</span>
            </div>
            <div className={`flex items-center gap-1.5 ${countdown ? "block" : "hidden"}`}>
              <Timer className="w-3 h-3" />
              <span>Next ~{countdown}</span>
            </div>
          </div>

          {/* ── Regime & session ─────────────────────────────────────────── */}
          <div className="flex flex-wrap gap-2">
            <div className={`${cycleDecision?.regime ? "block" : "hidden"}`}>
              <Badge variant="outline" className="text-[9px] text-primary border-primary/20 bg-primary/5">
                {cycleDecision?.regime}
              </Badge>
            </div>
            <div className={`${cycleDecision?.volatility ? "block" : "hidden"}`}>
              <Badge variant="outline" className="text-[9px] text-gray-400 border-gray-600/20">
                {cycleDecision?.volatility} Vol
              </Badge>
            </div>
            <div className={`${cycleDecision?.session ? "block" : "hidden"}`}>
              <Badge variant="outline" className="text-[9px] text-sky-400 border-sky-500/20 bg-sky-500/5 flex items-center gap-1">
                <Wifi className="w-2.5 h-2.5" />
                {cycleDecision?.session?.split("/")[0]}
              </Badge>
            </div>
          </div>

        </div>
      </CardContent>
    </Card>
  );
}

export default memo(LiveSignalCenter);
