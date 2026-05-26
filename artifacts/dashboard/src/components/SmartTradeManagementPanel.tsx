// ─────────────────────────────────────────────────────────────────────────────
// SmartTradeManagementPanel — Institutional Smart Trade Management Engine UI
//
// Shows live status of every open trade being managed by the Python engine:
//   · Management mode (aggressive / balanced / conservative)
//   · Break-even status + level
//   · Trailing stop status + distance
//   · TP1 / TP2 partial target progress
//   · Exit AI score gauge with reasons
//   · Exhaustion + reversal alerts
//   · Dynamic SL/TP adjustment history
//   · Session & regime context
// ─────────────────────────────────────────────────────────────────────────────

import { memo } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import type { SmartTradeManagementData, ManagedTradeState } from "@/types/bot";
import {
  Shield, TrendingUp, TrendingDown, Target, AlertTriangle,
  Zap, Activity, ChevronRight, Clock, BarChart2, RefreshCw,
} from "lucide-react";

// ── Helpers ───────────────────────────────────────────────────────────────────

const fmt2 = (n?: number | null) => n != null ? n.toFixed(2) : "—";
const fmtPct = (n?: number | null) => n != null ? `${n.toFixed(1)}%` : "—";
const fmtUsd = (n?: number | null) =>
  n != null
    ? new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2 }).format(n)
    : "—";

function fmtAge(iso?: string | null): string {
  if (!iso) return "—";
  const ms = Date.now() - new Date(iso).getTime();
  const s  = Math.floor(ms / 1000);
  if (s < 60)  return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60)  return `${m}m ago`;
  return `${Math.floor(m / 60)}h ago`;
}

// ── Mode badge ────────────────────────────────────────────────────────────────

function ModeBadge({ mode }: { mode: string }) {
  const cfg: Record<string, { label: string; cls: string }> = {
    aggressive:   { label: "AGGRESSIVE",   cls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30" },
    balanced:     { label: "BALANCED",     cls: "bg-blue-500/15    text-blue-300    border-blue-500/30" },
    conservative: { label: "CONSERVATIVE", cls: "bg-amber-500/15   text-amber-300   border-amber-500/30" },
  };
  const c = cfg[mode] ?? { label: mode.toUpperCase(), cls: "bg-gray-500/15 text-gray-300 border-gray-500/30" };
  return (
    <span className={`text-[10px] font-bold px-2 py-0.5 rounded border tracking-wider ${c.cls}`}>
      {c.label}
    </span>
  );
}

// ── Exit score gauge ──────────────────────────────────────────────────────────

function ExitScoreGauge({ score }: { score: number }) {
  const pct = Math.min(score, 100);
  const color =
    pct >= 80 ? "bg-red-500"    :
    pct >= 60 ? "bg-orange-400" :
    pct >= 40 ? "bg-amber-400"  :
    "bg-emerald-500";
  const label =
    pct >= 80 ? "EXIT NOW"   :
    pct >= 60 ? "CAUTION"    :
    pct >= 40 ? "MONITOR"    :
    "HOLD";
  const textColor =
    pct >= 80 ? "text-red-400"    :
    pct >= 60 ? "text-orange-400" :
    pct >= 40 ? "text-amber-400"  :
    "text-emerald-400";

  return (
    <div className="flex items-center gap-2">
      <div className="flex-1 h-1.5 bg-muted rounded-full overflow-hidden">
        <div className={`h-full rounded-full transition-all ${color}`} style={{ width: `${pct}%` }} />
      </div>
      <span className={`text-[10px] font-bold w-[72px] text-right ${textColor}`}>
        {pct} · {label}
      </span>
    </div>
  );
}

// ── Progress bar for TP journey ───────────────────────────────────────────────

function TpJourneyBar({ trade }: { trade: ManagedTradeState }) {
  const { direction, entry_price, current_price, tp1_level, tp2_level, current_sl } = trade;

  // Range: from SL to TP2
  const lo = direction === "BUY"  ? current_sl   : tp2_level;
  const hi = direction === "BUY"  ? tp2_level    : current_sl;
  const range = hi - lo;

  if (range <= 0) return null;

  const pct = (v: number) => Math.max(0, Math.min(100, ((v - lo) / range) * 100));

  const entryPct   = pct(entry_price);
  const pricePct   = pct(current_price);
  const tp1Pct     = pct(tp1_level);
  const tp2Pct     = pct(tp2_level);
  const slPct      = 0;

  return (
    <div className="relative h-5 rounded bg-muted/40 overflow-visible mt-1">
      {/* Fill from entry to current */}
      <div
        className={`absolute top-0 h-full rounded transition-all ${
          direction === "BUY" ? "bg-emerald-500/20" : "bg-red-500/20"
        }`}
        style={{
          left:  `${Math.min(entryPct, pricePct)}%`,
          width: `${Math.abs(pricePct - entryPct)}%`,
        }}
      />

      {/* SL marker */}
      <div
        className="absolute top-0 h-full w-0.5 bg-red-500/70"
        style={{ left: `${direction === "BUY" ? 0 : 100}%` }}
        title={`SL: ${fmt2(current_sl)}`}
      />

      {/* Entry marker */}
      <div className="absolute top-0 h-full w-0.5 bg-gray-400/60" style={{ left: `${entryPct}%` }} title={`Entry: ${fmt2(entry_price)}`} />

      {/* TP1 marker */}
      <div className="absolute top-0 h-full w-0.5 bg-amber-400/70" style={{ left: `${tp1Pct}%` }} title={`TP1: ${fmt2(tp1_level)}`} />

      {/* TP2 marker */}
      <div className="absolute top-0 h-full w-0.5 bg-emerald-400/70" style={{ left: `${direction === "BUY" ? 100 : 0}%` }} title={`TP2: ${fmt2(tp2_level)}`} />

      {/* Current price triangle */}
      <div
        className={`absolute -top-0.5 w-1.5 h-5 flex items-center justify-center ${direction === "BUY" ? "text-emerald-400" : "text-red-400"}`}
        style={{ left: `${pricePct}%`, transform: "translateX(-50%)" }}
      >
        <div className={`w-1.5 h-1.5 rotate-45 ${direction === "BUY" ? "bg-emerald-400" : "bg-red-400"}`} />
      </div>

      {/* Labels */}
      <div className="absolute -bottom-4 left-0 text-[9px] text-red-400/70">SL</div>
      <div className="absolute -bottom-4 text-[9px] text-amber-400/70" style={{ left: `${tp1Pct}%`, transform: "translateX(-50%)" }}>T1</div>
      <div className="absolute -bottom-4 right-0 text-[9px] text-emerald-400/70">T2</div>
    </div>
  );
}

// ── Single managed trade card ─────────────────────────────────────────────────

function ManagedTradeCard({ managed }: { managed: ManagedTradeState }) {
  const isLong = managed.direction === "BUY";
  const pnlPos = managed.float_pnl_usd >= 0;
  const dirColor = isLong ? "text-emerald-400" : "text-red-400";
  const dirBg    = isLong ? "bg-emerald-500/10 border-emerald-500/20" : "bg-red-500/10 border-red-500/20";

  const slChanged = Math.abs(managed.current_sl - managed.original_sl) > 0.01;
  const tpChanged = Math.abs(managed.current_tp - managed.original_tp) > 0.01;

  return (
    <div className={`rounded-lg border p-3 space-y-3 ${dirBg}`}>

      {/* Trade header */}
      <div className="flex items-start justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-2 flex-wrap">
          <Badge variant="outline" className={`text-[10px] font-bold px-2 ${isLong ? "text-emerald-400 border-emerald-500/30" : "text-red-400 border-red-500/30"}`}>
            {managed.direction}
          </Badge>
          <span className="text-[10px] text-muted-foreground font-mono">{managed.trade_id.slice(0, 8)}</span>
          <span className="text-[10px] text-muted-foreground">{managed.strategy}</span>
          <ModeBadge mode={managed.management_mode} />
        </div>
        <div className="flex items-center gap-1.5">
          <Badge variant="outline" className="text-[10px] border-border/40">{managed.session}</Badge>
          <span className="text-[10px] text-muted-foreground">
            <Clock className="w-3 h-3 inline mr-0.5" />
            {fmtAge(managed.open_time)}
          </span>
        </div>
      </div>

      {/* Price + PnL row */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div>
          <div className="text-[9px] text-muted-foreground uppercase tracking-wide mb-0.5">Entry</div>
          <div className="text-xs font-mono font-bold text-foreground">{fmt2(managed.entry_price)}</div>
        </div>
        <div>
          <div className="text-[9px] text-muted-foreground uppercase tracking-wide mb-0.5">Now</div>
          <div className={`text-xs font-mono font-bold ${dirColor}`}>{fmt2(managed.current_price)}</div>
        </div>
        <div>
          <div className="text-[9px] text-muted-foreground uppercase tracking-wide mb-0.5">Float P&L</div>
          <div className={`text-xs font-bold ${pnlPos ? "text-emerald-400" : "text-red-400"}`}>
            {fmtUsd(managed.float_pnl_usd)}
          </div>
        </div>
        <div>
          <div className="text-[9px] text-muted-foreground uppercase tracking-wide mb-0.5">ATR</div>
          <div className="text-xs font-mono text-muted-foreground">
            {fmt2(managed.current_atr)}
            {managed.atr_at_entry !== managed.current_atr && (
              <span className="text-[9px] text-muted-foreground/50 ml-1">(e:{fmt2(managed.atr_at_entry)})</span>
            )}
          </div>
        </div>
      </div>

      {/* TP Journey visualization */}
      <div className="pb-5">
        <div className="text-[9px] text-muted-foreground uppercase tracking-wide mb-1">Position Journey (SL → TP2)</div>
        <TpJourneyBar trade={managed} />
      </div>

      {/* SL / TP grid */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div>
          <div className="text-[9px] text-muted-foreground uppercase tracking-wide mb-0.5">Curr SL</div>
          <div className={`text-xs font-mono ${slChanged ? "text-amber-300" : "text-foreground"}`}>
            {fmt2(managed.current_sl)}
            {slChanged && <span className="text-[9px] text-muted-foreground ml-1">(was {fmt2(managed.original_sl)})</span>}
          </div>
        </div>
        <div>
          <div className="text-[9px] text-muted-foreground uppercase tracking-wide mb-0.5">Curr TP</div>
          <div className={`text-xs font-mono ${tpChanged ? "text-blue-300" : "text-foreground"}`}>
            {fmt2(managed.current_tp)}
            {tpChanged && <span className="text-[9px] text-muted-foreground ml-1">(was {fmt2(managed.original_tp)})</span>}
          </div>
        </div>
        <div>
          <div className="text-[9px] text-muted-foreground uppercase tracking-wide mb-0.5">TP1</div>
          <div className={`text-xs font-mono ${managed.tp1_hit ? "text-amber-400 line-through" : "text-foreground"}`}>
            {fmt2(managed.tp1_level)}
            {managed.tp1_hit && <span className="ml-1 text-amber-400 no-underline">✓</span>}
          </div>
        </div>
        <div>
          <div className="text-[9px] text-muted-foreground uppercase tracking-wide mb-0.5">TP2</div>
          <div className={`text-xs font-mono ${managed.tp2_hit ? "text-emerald-400 line-through" : "text-foreground"}`}>
            {fmt2(managed.tp2_level)}
            {managed.tp2_hit && <span className="ml-1 text-emerald-400 no-underline">✓</span>}
          </div>
        </div>
      </div>

      {/* Status badges row */}
      <div className="flex flex-wrap gap-1.5">

        {managed.be_activated ? (
          <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-blue-500/15 text-blue-300 border border-blue-500/25">
            <Shield className="w-3 h-3" />BE @ {fmt2(managed.be_price)}
          </span>
        ) : (
          <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-muted/40 text-muted-foreground border border-border/30">
            <Shield className="w-3 h-3" />BE pending
          </span>
        )}

        {managed.trailing_active ? (
          <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-purple-500/15 text-purple-300 border border-purple-500/25">
            <Activity className="w-3 h-3" />Trail {fmt2(managed.trailing_distance)} pts
          </span>
        ) : (
          <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-muted/40 text-muted-foreground border border-border/30">
            <Activity className="w-3 h-3" />Trail pending
          </span>
        )}

        {managed.tp1_hit && (
          <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300 border border-amber-500/25">
            <Target className="w-3 h-3" />TP1 ✓
          </span>
        )}

        {managed.tp2_hit && (
          <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/25">
            <Target className="w-3 h-3" />TP2 ✓
          </span>
        )}

        <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-muted/40 text-muted-foreground border border-border/30">
          <BarChart2 className="w-3 h-3" />Trend {fmtPct(managed.trend_strength * 100)}
        </span>
      </div>

      {/* Exit AI score */}
      <div>
        <div className="flex items-center justify-between mb-1.5">
          <div className="flex items-center gap-1 text-[9px] text-muted-foreground uppercase tracking-wide">
            <Zap className="w-3 h-3" />Exit AI Score
          </div>
          <span className="text-[10px] text-muted-foreground">
            {managed.exit_score}/100
          </span>
        </div>
        <ExitScoreGauge score={managed.exit_score} />
        {managed.exit_reasons.length > 0 && (
          <div className="mt-1.5 space-y-0.5">
            {managed.exit_reasons.slice(0, 3).map((r, i) => (
              <div key={i} className="flex items-start gap-1 text-[9px] text-amber-400/80">
                <ChevronRight className="w-2.5 h-2.5 shrink-0 mt-0.5" />
                <span>{r}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Alerts row */}
      {(managed.reversal_alert || managed.exhaustion_detected) && (
        <div className="space-y-1">
          {managed.reversal_alert && (
            <div className="flex items-start gap-1.5 px-2.5 py-1.5 rounded bg-red-500/10 border border-red-500/20">
              <AlertTriangle className="w-3.5 h-3.5 shrink-0 text-red-400 mt-0.5" />
              <div>
                <div className="text-[10px] font-bold text-red-400">REVERSAL ALERT</div>
                <div className="text-[9px] text-red-400/70">{managed.reversal_reason}</div>
              </div>
            </div>
          )}
          {managed.exhaustion_detected && (
            <div className="flex items-start gap-1.5 px-2.5 py-1.5 rounded bg-amber-500/10 border border-amber-500/20">
              <AlertTriangle className="w-3.5 h-3.5 shrink-0 text-amber-400 mt-0.5" />
              <div>
                <div className="text-[10px] font-bold text-amber-400">TREND EXHAUSTION</div>
                <div className="text-[9px] text-amber-400/70">{managed.exhaustion_reason}</div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Adjustment log */}
      {managed.adjustments_made.length > 0 && (
        <div>
          <div className="text-[9px] text-muted-foreground uppercase tracking-wide mb-1">Adjustments</div>
          <div className="space-y-0.5">
            {managed.adjustments_made.slice(-5).map((adj, i) => (
              <div key={i} className="flex items-start gap-1 text-[9px] text-muted-foreground/80">
                <ChevronRight className="w-2.5 h-2.5 shrink-0 mt-0.5 text-primary/40" />
                <span className="font-mono">{adj}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

// ── Summary bar ───────────────────────────────────────────────────────────────

function SummaryBar({ data }: { data: SmartTradeManagementData }) {
  const items = [
    { label: "Trades",    value: data.trade_count,           color: "text-foreground" },
    { label: "BE Active", value: data.be_active_count,       color: "text-blue-400" },
    { label: "Trailing",  value: data.trailing_active_count, color: "text-purple-400" },
    { label: "Exit⚠",    value: data.exit_signal_count,     color: data.exit_signal_count > 0 ? "text-orange-400" : "text-muted-foreground" },
    { label: "Reversal",  value: data.reversal_alert_count,  color: data.reversal_alert_count > 0 ? "text-red-400" : "text-muted-foreground" },
    { label: "Exhausted", value: data.exhaustion_count,      color: data.exhaustion_count > 0 ? "text-amber-400" : "text-muted-foreground" },
  ];

  return (
    <div className="grid grid-cols-3 sm:grid-cols-6 gap-2">
      {items.map(it => (
        <div key={it.label} className="text-center p-2 rounded bg-muted/30 border border-border/30">
          <div className={`text-lg font-bold ${it.color}`}>{it.value}</div>
          <div className="text-[9px] text-muted-foreground uppercase tracking-wider">{it.label}</div>
        </div>
      ))}
    </div>
  );
}

// ── Main panel ────────────────────────────────────────────────────────────────

interface Props {
  data: SmartTradeManagementData | null;
}

function SmartTradeManagementPanel({ data }: Props) {
  const managed = data?.active_trades ?? {};
  const tradeKeys = Object.keys(managed);
  const hasData = !!data && !data._stale;
  const isEmpty = hasData && tradeKeys.length === 0;

  return (
    <Card className="border-border/50 bg-card/50 shadow-none">
      <CardHeader className="pb-3">
        <div className="flex items-start justify-between gap-2 flex-wrap">
          <div>
            <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-2">
              <Shield className="w-3.5 h-3.5 text-primary" />
              Smart Trade Management Engine
            </CardTitle>
            <div className="flex items-center gap-2 mt-1.5 flex-wrap">
              {data?.overall_mode && <ModeBadge mode={data.overall_mode} />}
              {data?.session && (
                <Badge variant="outline" className="text-[10px] border-border/40">{data.session}</Badge>
              )}
              {data?.regime && (
                <Badge variant="outline" className="text-[10px] border-border/40">{data.regime}</Badge>
              )}
              {data?.volatility && (
                <Badge variant="outline" className="text-[10px] border-border/40">Vol: {data.volatility}</Badge>
              )}
              {data?.market_atr != null && (
                <span className="text-[10px] text-muted-foreground font-mono">ATR {fmt2(data.market_atr)}</span>
              )}
              {data?.confidence_score != null && (
                <span className="text-[10px] text-muted-foreground font-mono">Conf {data.confidence_score.toFixed(0)}</span>
              )}
            </div>
          </div>
          <div className="text-right">
            <div className="flex items-center gap-1 text-[10px] text-muted-foreground">
              <RefreshCw className="w-3 h-3" />
              {data?.last_run ? fmtAge(data.last_run) : "never"}
            </div>
            {data?._stale && (
              <Badge variant="outline" className="text-[10px] mt-1 text-amber-400 border-amber-500/30">STALE</Badge>
            )}
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">

        {/* Summary counters */}
        {data && <SummaryBar data={data} />}

        {/* No-trades message */}
        {isEmpty && (
          <div className="text-center py-8 text-muted-foreground/50">
            <Shield className="w-8 h-8 mx-auto mb-2 opacity-30" />
            <div className="text-sm">No open trades being managed</div>
            <div className="text-xs mt-1">Management engine is ready — waiting for open positions</div>
          </div>
        )}

        {/* Stale / no data message */}
        {!data && (
          <div className="text-center py-8 text-muted-foreground/50">
            <Activity className="w-8 h-8 mx-auto mb-2 opacity-30" />
            <div className="text-sm">Awaiting first management cycle</div>
            <div className="text-xs mt-1">Engine runs automatically when bot is active</div>
          </div>
        )}

        {/* Trade cards */}
        {tradeKeys.length > 0 && (
          <div className="space-y-3">
            {tradeKeys.map(tid => (
              <ManagedTradeCard key={tid} managed={managed[tid]} />
            ))}
          </div>
        )}

        {/* Context row */}
        {data && data.trade_count === 0 && data.market_price != null && (
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-1 border-t border-border/30">
            <div className="text-center">
              <div className="text-[9px] text-muted-foreground uppercase tracking-wide">Price</div>
              <div className="text-xs font-mono">{fmt2(data.market_price)}</div>
            </div>
            <div className="text-center">
              <div className="text-[9px] text-muted-foreground uppercase tracking-wide">ATR</div>
              <div className="text-xs font-mono">{fmt2(data.market_atr)}</div>
            </div>
            <div className="text-center">
              <div className="text-[9px] text-muted-foreground uppercase tracking-wide">Trend</div>
              <div className="text-xs font-mono">{data.trend_strength != null ? fmtPct(data.trend_strength * 100) : "—"}</div>
            </div>
            <div className="text-center">
              <div className="text-[9px] text-muted-foreground uppercase tracking-wide">Confidence</div>
              <div className="text-xs font-mono">{data.confidence_score != null ? data.confidence_score.toFixed(0) : "—"}</div>
            </div>
          </div>
        )}

      </CardContent>
    </Card>
  );
}

export default memo(SmartTradeManagementPanel);
