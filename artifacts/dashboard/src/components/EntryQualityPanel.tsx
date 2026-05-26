/**
 * EntryQualityPanel
 * ─────────────────
 * Smart Entry Confirmation Engine — 0-100 institutional quality gate display.
 *
 * Shows:
 *   - Entry Quality Score ring (0-100) with tier classification
 *   - 15 factor bars with individual scores and weights
 *   - Accept/block explanation
 *   - Adaptive weight visualisation
 *   - Real-time updates every 15s (poll GET /entry-quality)
 */

import { useQuery } from "@tanstack/react-query";
import {
  TrendingUp, TrendingDown, Shield, Activity, BarChart2,
  Zap, Brain, Target, Clock, CheckCircle, XCircle,
  ChevronDown, ChevronUp, Info, Layers,
} from "lucide-react";
import { useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { safeNum, safeClamp } from "@/lib/fmt";

// ── Types ─────────────────────────────────────────────────────────────────────

interface FactorData {
  score:        number;
  detail:       string;
  weight:       number;
  label:        string;
  contribution: number;
}

interface EntryQualityState {
  available:      boolean;
  enabled:        boolean;
  signal:         string | null;
  score:          number | null;
  tier:           string | null;
  tier_label:     string | null;
  tier_color:     string | null;
  hard_block:     boolean;
  lot_boost:      number;
  explanation:    string | null;
  block_reasons:  string[];
  accept_reasons: string[];
  factors:        Record<string, FactorData> | null;
  weights_used:   Record<string, number> | null;
  timestamp_utc:  string | null;
}

// ── Factor icon mapping ────────────────────────────────────────────────────────

const FACTOR_ICONS: Record<string, React.ReactNode> = {
  htf_trend:         <TrendingUp   className="w-3 h-3" />,
  mtf_trend:         <TrendingUp   className="w-3 h-3 opacity-70" />,
  micro_confirm:     <Activity     className="w-3 h-3" />,
  ema_strength:      <BarChart2    className="w-3 h-3" />,
  rsi_health:        <Target       className="w-3 h-3" />,
  atr_volatility:    <Zap          className="w-3 h-3" />,
  spread_quality:    <Layers       className="w-3 h-3" />,
  risk_safety:       <Shield       className="w-3 h-3" />,
  anti_manipulation: <Shield       className="w-3 h-3" />,
  breakout_integrity:<TrendingDown className="w-3 h-3" />,
  session_quality:   <Clock        className="w-3 h-3" />,
  momentum:          <Activity     className="w-3 h-3" />,
  confluences:       <Layers       className="w-3 h-3" />,
  ai_probability:    <Brain        className="w-3 h-3" />,
  historical_quality:<BarChart2    className="w-3 h-3" />,
};

// Preferred display order
const FACTOR_ORDER = [
  "htf_trend", "mtf_trend", "micro_confirm", "ema_strength",
  "rsi_health", "atr_volatility", "spread_quality", "risk_safety",
  "anti_manipulation", "breakout_integrity", "session_quality",
  "momentum", "confluences", "ai_probability", "historical_quality",
];

// ── Fetch hooks ────────────────────────────────────────────────────────────────

function useEntryQuality() {
  return useQuery<EntryQualityState>({
    queryKey: ["entry-quality"],
    queryFn: async () => {
      const res = await fetch("/api/entry-quality");
      if (!res.ok) throw new Error("entry-quality unavailable");
      return res.json();
    },
    refetchInterval: 15_000,
    retry: false,
  });
}

// ── Sub-components ────────────────────────────────────────────────────────────

function ScoreRing({ score, tier }: { score: number; tier: string }) {
  const safe  = safeClamp(score, 0, 100);
  const r     = 42;
  const circ  = 2 * Math.PI * r;
  const fill  = (safe / 100) * circ;

  const color =
    tier === "BLOCKED"          ? "#ef4444" :
    tier === "HIGH_CONFIDENCE"  ? "#10b981" : "#f59e0b";
  const textCls =
    tier === "BLOCKED"          ? "text-red-400" :
    tier === "HIGH_CONFIDENCE"  ? "text-emerald-400" : "text-amber-400";

  return (
    <div className="relative w-28 h-28">
      <svg viewBox="0 0 100 100" className="w-full h-full -rotate-90">
        {/* Track */}
        <circle cx="50" cy="50" r={r} fill="none"
          stroke="currentColor" strokeWidth="8"
          className="text-border/30" />
        {/* Progress */}
        <circle cx="50" cy="50" r={r} fill="none"
          stroke={color} strokeWidth="8" strokeLinecap="round"
          strokeDasharray={`${fill} ${circ}`}
          style={{ transition: "stroke-dasharray 0.7s ease" }} />
        {/* Threshold markers */}
        {[40, 70].map(pct => {
          const angle = (pct / 100) * 2 * Math.PI - Math.PI / 2;
          const mx = 50 + (r + 6) * Math.cos(angle);
          const my = 50 + (r + 6) * Math.sin(angle);
          return <circle key={pct} cx={mx} cy={my} r="2" fill="#6b7280" />;
        })}
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className={`text-2xl font-bold font-mono ${textCls}`}>{safeNum(score, 0)}</span>
        <span className="text-[9px] text-muted-foreground">/ 100</span>
      </div>
    </div>
  );
}

function TierBadge({ tier, tierLabel }: { tier: string; tierLabel: string }) {
  const styles: Record<string, string> = {
    BLOCKED:         "bg-red-500/20 text-red-400 border-red-500/40",
    NORMAL:          "bg-amber-500/15 text-amber-400 border-amber-500/30",
    HIGH_CONFIDENCE: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
  };
  return (
    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[10px] font-mono font-bold ${styles[tier] ?? styles.NORMAL}`}>
      {tier === "BLOCKED" ? <XCircle className="w-3 h-3" /> : <CheckCircle className="w-3 h-3" />}
      {tierLabel}
    </span>
  );
}

interface FactorBarProps {
  factor: FactorData;
  factorKey: string;
  rank: "top" | "bottom" | "normal";
}

function FactorBar({ factor, factorKey, rank }: FactorBarProps) {
  const score = safeClamp(factor.score, 0, 100);
  const barColor =
    score >= 70 ? "bg-emerald-500" :
    score >= 40 ? "bg-amber-500"   : "bg-red-500";
  const borderColor =
    rank === "top"    ? "border-emerald-500/20 bg-emerald-500/5"  :
    rank === "bottom" ? "border-red-500/20 bg-red-500/5"          : "";

  return (
    <div className={`flex items-center gap-2 px-2 py-1 rounded ${borderColor} ${borderColor ? "border" : ""}`}>
      <div className="shrink-0 text-muted-foreground w-3.5">
        {FACTOR_ICONS[factorKey] ?? <Activity className="w-3 h-3" />}
      </div>
      <div className="flex-1 min-w-0">
        <div className="flex items-center justify-between gap-1 mb-0.5">
          <span className="text-[10px] text-foreground/75 truncate">{factor.label}</span>
          <div className="flex items-center gap-1.5 shrink-0">
            <span className="text-[9px] text-muted-foreground font-mono w-4 text-right">
              {safeNum(factor.weight, 0)}%
            </span>
            <span className={`text-[10px] font-mono font-bold ${
              score >= 70 ? "text-emerald-400" :
              score >= 40 ? "text-amber-400"   : "text-red-400"
            }`}>{safeNum(score, 0)}</span>
          </div>
        </div>
        <div className="w-full h-1 bg-border/30 rounded-full overflow-hidden">
          <div
            className={`h-full rounded-full ${barColor} transition-all duration-500`}
            style={{ width: `${score}%` }}
          />
        </div>
        <p className="text-[9px] text-muted-foreground mt-0.5 truncate">{factor.detail}</p>
      </div>
    </div>
  );
}

// ── Main Component ────────────────────────────────────────────────────────────

export default function EntryQualityPanel() {
  const { data, isLoading } = useEntryQuality();
  const [expanded, setExpanded] = useState(false);

  if (isLoading) {
    return (
      <Card className="border-border/50 bg-card/50 shadow-none">
        <CardHeader className="pb-2">
          <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-1.5">
            <Target className="w-3.5 h-3.5" /> Entry Quality Score
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <Skeleton className="h-28 w-full" />
          <Skeleton className="h-4 w-3/4" />
          <Skeleton className="h-4 w-1/2" />
        </CardContent>
      </Card>
    );
  }

  const eq = data;

  if (!eq?.available || eq.score === null) {
    return (
      <Card className="border-border/50 bg-card/50 shadow-none">
        <CardHeader className="pb-2">
          <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-1.5">
            <Target className="w-3.5 h-3.5" /> Entry Quality Score
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="flex items-center gap-2 text-muted-foreground text-xs py-6 justify-center">
            <Info className="w-4 h-4" />
            <span>Score available once bot starts evaluating signals</span>
          </div>
          {/* Threshold legend */}
          <div className="flex items-center justify-center gap-4 mt-2">
            <span className="flex items-center gap-1 text-[10px] text-red-400">
              <span className="w-2 h-2 rounded-full bg-red-500 inline-block" />
              0–39 Blocked
            </span>
            <span className="flex items-center gap-1 text-[10px] text-amber-400">
              <span className="w-2 h-2 rounded-full bg-amber-500 inline-block" />
              40–69 Normal
            </span>
            <span className="flex items-center gap-1 text-[10px] text-emerald-400">
              <span className="w-2 h-2 rounded-full bg-emerald-500 inline-block" />
              70–100 High
            </span>
          </div>
        </CardContent>
      </Card>
    );
  }

  const score       = eq.score ?? 0;
  const tier        = eq.tier ?? "NORMAL";
  const tierLabel   = eq.tier_label ?? "Normal";
  const explanation = eq.explanation ?? "";
  const factors     = eq.factors ?? {};
  const blocked     = eq.hard_block;

  // Sort factors for display
  const orderedFactors = FACTOR_ORDER
    .filter(k => factors[k])
    .map(k => ({ key: k, ...factors[k] }));

  // Top 3 and bottom 3 by score
  const sorted      = [...orderedFactors].sort((a, b) => b.score - a.score);
  const topKeys     = new Set(sorted.slice(0, 3).map(f => f.key));
  const bottomKeys  = new Set(sorted.slice(-3).map(f => f.key));

  // Factors to show when collapsed (top3 + bottom3)
  const keyFactors  = orderedFactors.filter(f => topKeys.has(f.key) || bottomKeys.has(f.key));
  const displayList = expanded ? orderedFactors : keyFactors;

  const avgScore = orderedFactors.length
    ? orderedFactors.reduce((a, f) => a + f.score, 0) / orderedFactors.length
    : 0;

  return (
    <Card className={`border-border/50 bg-card/50 shadow-none ${blocked ? "border-red-500/40" : tier === "HIGH_CONFIDENCE" ? "border-emerald-500/20" : ""}`}>
      <CardHeader className="pb-2 flex flex-row items-center justify-between">
        <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-1.5">
          <Target className="w-3.5 h-3.5" /> Entry Quality Score
        </CardTitle>
        <div className="flex items-center gap-1.5">
          {eq.signal && eq.signal !== "NO TRADE" && (
            <Badge variant="outline" className="text-[9px] border-border/50">
              {eq.signal}
            </Badge>
          )}
          <TierBadge tier={tier} tierLabel={tierLabel} />
        </div>
      </CardHeader>

      <CardContent className="space-y-4">

        {/* ── Score + explanation row ── */}
        <div className="flex items-center gap-4">
          <ScoreRing score={score} tier={tier} />
          <div className="flex-1 space-y-2 min-w-0">
            {/* Explanation */}
            <div className={`text-[11px] font-medium leading-snug ${
              blocked ? "text-red-400" :
              tier === "HIGH_CONFIDENCE" ? "text-emerald-400" : "text-foreground/80"
            }`}>
              {explanation}
            </div>

            {/* Block reasons */}
            {eq.block_reasons.length > 0 && (
              <div className="space-y-0.5">
                {eq.block_reasons.map((r, i) => (
                  <div key={i} className="flex items-center gap-1 text-[10px] text-red-400">
                    <XCircle className="w-3 h-3 shrink-0" />{r}
                  </div>
                ))}
              </div>
            )}

            {/* Accept reasons */}
            {eq.accept_reasons.length > 0 && !blocked && (
              <div className="space-y-0.5">
                {eq.accept_reasons.slice(0, 2).map((r, i) => (
                  <div key={i} className="flex items-center gap-1 text-[10px] text-emerald-400">
                    <CheckCircle className="w-3 h-3 shrink-0" />{r}
                  </div>
                ))}
              </div>
            )}

            {/* Lot boost indicator */}
            {tier === "HIGH_CONFIDENCE" && eq.lot_boost > 1.0 && (
              <div className="flex items-center gap-1 text-[10px] text-emerald-400/80">
                <Zap className="w-3 h-3" />
                Lot boost ×{safeNum(eq.lot_boost, 2)} (high confidence)
              </div>
            )}

            {eq.timestamp_utc && (
              <div className="text-[9px] text-muted-foreground">
                Updated {eq.timestamp_utc}
              </div>
            )}
          </div>
        </div>

        {/* ── Threshold scale ── */}
        <div className="relative h-3 rounded-full overflow-hidden bg-gradient-to-r from-red-500/40 via-amber-500/40 to-emerald-500/40">
          {/* Current score indicator */}
          <div
            className="absolute top-0 bottom-0 w-0.5 bg-white/80 rounded-full transition-all"
            style={{ left: `${safeClamp(score, 0, 100)}%` }}
          />
          {/* Threshold markers */}
          <div className="absolute top-0 bottom-0 w-px bg-white/30" style={{ left: "40%" }} />
          <div className="absolute top-0 bottom-0 w-px bg-white/30" style={{ left: "70%" }} />
        </div>
        <div className="flex justify-between text-[9px] text-muted-foreground -mt-2">
          <span className="text-red-400">0 — Blocked</span>
          <span className="text-amber-400">40 — Normal</span>
          <span className="text-emerald-400">70 — High Conf</span>
          <span>100</span>
        </div>

        {/* ── Factor bars ── */}
        <div className="space-y-0.5">
          <div className="flex items-center justify-between mb-1">
            <div className="text-[9px] text-muted-foreground uppercase tracking-widest">
              {expanded ? "All 15 Factors" : "Key Factors"} · avg {safeNum(avgScore, 0)}/100
            </div>
            <button
              onClick={() => setExpanded(e => !e)}
              className="text-[9px] text-muted-foreground hover:text-foreground flex items-center gap-0.5 transition-colors"
            >
              {expanded ? <><ChevronUp className="w-3 h-3" />Collapse</> : <><ChevronDown className="w-3 h-3" />All factors</>}
            </button>
          </div>

          {displayList.map(f => (
            <FactorBar
              key={f.key}
              factor={f}
              factorKey={f.key}
              rank={topKeys.has(f.key) ? "top" : bottomKeys.has(f.key) ? "bottom" : "normal"}
            />
          ))}
        </div>

        {/* ── Weight distribution (when expanded) ── */}
        {expanded && eq.weights_used && (
          <div className="border border-border/30 rounded-md px-3 py-2">
            <div className="text-[9px] text-muted-foreground uppercase tracking-widest mb-2">
              Adaptive Weights (AI-calibrated)
            </div>
            <div className="grid grid-cols-2 gap-x-4 gap-y-1">
              {Object.entries(eq.weights_used)
                .sort(([, a], [, b]) => b - a)
                .map(([k, w]) => (
                  <div key={k} className="flex items-center gap-1.5">
                    <div className="flex-1 h-1 bg-border/30 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-blue-500/60 rounded-full"
                        style={{ width: `${Math.min(100, (w / 15) * 100)}%` }}
                      />
                    </div>
                    <span className="text-[9px] text-muted-foreground font-mono w-8 text-right">
                      {safeNum(w, 1)}%
                    </span>
                  </div>
                ))}
            </div>
          </div>
        )}

      </CardContent>
    </Card>
  );
}
