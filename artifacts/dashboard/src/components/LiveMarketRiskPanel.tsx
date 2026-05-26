/**
 * LiveMarketRiskPanel
 * ───────────────────
 * Real-time Market Microstructure + Anti-Manipulation risk display.
 * Reads from GET /microstructure and shows:
 *   - AI Market Environment Score (0-100)
 *   - Safety Mode (SAFE / NORMAL / AGGRESSIVE)
 *   - Active protection flags (spread, sweep, volatility, open-market)
 *   - Per-engine detail breakdown
 */

import { useQuery } from "@tanstack/react-query";
import {
  Shield, AlertTriangle, TrendingUp, Zap, Activity,
  Clock, Eye, BarChart2, CheckCircle, XCircle, Info,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { safeNum, safeClamp } from "@/lib/fmt";

// ── Types ─────────────────────────────────────────────────────────────────────

interface OpenProtect {
  active: boolean;
  remaining_minutes: number;
  elapsed_minutes: number;
  confidence_boost: number;
  max_spread_mult: number | null;
  description: string;
}

interface SpreadAnomaly {
  anomaly: boolean;
  explosion: boolean;
  spike_rate: boolean;
  current_spread: number | null;
  baseline: number | null;
  ratio: number | null;
  rate_of_change: number | null;
  description: string;
  score_penalty: number;
}

interface LiquiditySweep {
  sweep_detected: boolean;
  manipulation_risk: string;
  wick_ratio: number | null;
  description: string;
  score_penalty: number;
}

interface FalseBreakout {
  trap_detected: boolean;
  confirmation_score: number;
  consecutive_closes: number;
  description: string;
  score_penalty: number;
}

interface VolatilityShock {
  shock_detected: boolean;
  gap_detected: boolean;
  atr_ratio: number | null;
  gap_pct: number | null;
  stabilizing: boolean;
  description: string;
  score_penalty: number;
}

interface SessionIntel {
  session_type: string;
  liquidity_quality: string;
  in_transition: boolean;
  confidence_adjust: number;
  risk_multiplier: number;
  description: string;
  score_penalty: number;
}

interface EnvScore {
  score: number;
  grade: string;
  grade_color: string;
  penalties: Record<string, number>;
  total_penalty: number;
}

interface SafetyMode {
  mode: string;
  min_env_score: number;
  lot_mult: number;
  min_confidence: number;
  description: string;
}

interface MicrostructureState {
  available: boolean;
  enabled: boolean;
  hard_block: boolean;
  block_reason: string;
  env_score: number | null;
  env_grade: string | null;
  env_grade_color: string | null;
  safety_mode: SafetyMode | null;
  min_confidence: number | null;
  warnings: string[];
  warning_count: number;
  spread_baseline: number | null;
  timestamp_utc: string | null;
  details: {
    open_protect: OpenProtect;
    spread_anomaly: SpreadAnomaly;
    liquidity_sweep: LiquiditySweep;
    false_breakout: FalseBreakout;
    volatility_shock: VolatilityShock;
    session_intel: SessionIntel;
    env_score: EnvScore;
  } | null;
}

// ── Fetch ─────────────────────────────────────────────────────────────────────

function useMicrostructure() {
  return useQuery<MicrostructureState>({
    queryKey: ["microstructure"],
    queryFn: async () => {
      const res = await fetch("/api/microstructure");
      if (!res.ok) throw new Error("microstructure unavailable");
      return res.json();
    },
    refetchInterval: 15_000,
    retry: false,
  });
}

// ── Sub-components ────────────────────────────────────────────────────────────

function EnvScoreRing({ score, grade, color }: { score: number; grade: string; color: string }) {
  const safe  = safeClamp(score, 0, 100);
  const r     = 36;
  const circ  = 2 * Math.PI * r;
  const fill  = (safe / 100) * circ;

  const strokeColor =
    color === "green" ? "#10b981" :
    color === "amber" ? "#f59e0b" : "#ef4444";

  const textColor =
    color === "green" ? "text-emerald-400" :
    color === "amber" ? "text-amber-400"   : "text-red-400";

  return (
    <div className="flex flex-col items-center gap-1">
      <div className="relative w-24 h-24">
        <svg viewBox="0 0 88 88" className="w-full h-full -rotate-90">
          <circle cx="44" cy="44" r={r} fill="none" stroke="currentColor"
            strokeWidth="7" className="text-border/30" />
          <circle cx="44" cy="44" r={r} fill="none" stroke={strokeColor}
            strokeWidth="7" strokeLinecap="round"
            strokeDasharray={`${fill} ${circ}`}
            style={{ transition: "stroke-dasharray 0.6s ease" }} />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <span className={`text-xl font-bold font-mono ${textColor}`}>{safeNum(score, 0)}</span>
          <span className="text-[9px] text-muted-foreground">/ 100</span>
        </div>
      </div>
      <span className={`text-[11px] font-semibold font-mono ${textColor}`}>{grade}</span>
    </div>
  );
}

function SafeModeBadge({ mode }: { mode: string }) {
  const styles: Record<string, string> = {
    SAFE:       "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
    NORMAL:     "bg-blue-500/15 text-blue-400 border-blue-500/30",
    AGGRESSIVE: "bg-orange-500/15 text-orange-400 border-orange-500/30",
  };
  const icons: Record<string, React.ReactNode> = {
    SAFE:       <Shield className="w-3 h-3" />,
    NORMAL:     <Activity className="w-3 h-3" />,
    AGGRESSIVE: <Zap className="w-3 h-3" />,
  };
  const cls = styles[mode] ?? "bg-gray-500/15 text-gray-400 border-gray-500/30";
  return (
    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[10px] font-mono font-bold ${cls}`}>
      {icons[mode] ?? null}{mode}
    </span>
  );
}

interface EngineRowProps {
  icon: React.ReactNode;
  label: string;
  ok: boolean;
  risk: "LOW" | "MODERATE" | "ELEVATED" | "HIGH" | "none" | string;
  detail: string;
  penalty: number;
}

function EngineRow({ icon, label, ok, risk, detail, penalty }: EngineRowProps) {
  const riskColor =
    risk === "HIGH"     ? "text-red-400" :
    risk === "ELEVATED" ? "text-orange-400" :
    risk === "MODERATE" ? "text-amber-400"  : "text-emerald-400";

  return (
    <div className="flex items-start gap-2 py-1.5 border-b border-border/20 last:border-0">
      <div className="shrink-0 mt-0.5 text-muted-foreground">{icon}</div>
      <div className="flex-1 min-w-0">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] text-foreground/80 font-medium">{label}</span>
          <div className="flex items-center gap-1.5 shrink-0">
            {penalty > 0 && (
              <span className="text-[9px] font-mono text-red-400/70">-{penalty}pt</span>
            )}
            {ok
              ? <CheckCircle className="w-3.5 h-3.5 text-emerald-500" />
              : <XCircle    className="w-3.5 h-3.5 text-red-500" />
            }
          </div>
        </div>
        <p className={`text-[10px] mt-0.5 ${ok ? "text-muted-foreground" : riskColor}`}>
          {detail}
        </p>
      </div>
    </div>
  );
}

function PenaltyBar({ label, value, max = 40 }: { label: string; value: number; max?: number }) {
  const pct = Math.min(100, (value / max) * 100);
  const color = value === 0 ? "bg-emerald-500" : value < 15 ? "bg-amber-500" : "bg-red-500";
  return (
    <div className="flex items-center gap-2">
      <span className="text-[9px] text-muted-foreground w-28 shrink-0 truncate">{label}</span>
      <div className="flex-1 h-1 bg-border/30 rounded-full overflow-hidden">
        <div className={`h-full rounded-full ${color} transition-all`} style={{ width: `${pct}%` }} />
      </div>
      <span className="text-[9px] font-mono text-muted-foreground w-5 text-right">{value}</span>
    </div>
  );
}

// ── Main Component ────────────────────────────────────────────────────────────

export default function LiveMarketRiskPanel() {
  const { data, isLoading } = useMicrostructure();

  if (isLoading) {
    return (
      <Card className="border-border/50 bg-card/50 shadow-none">
        <CardHeader className="pb-2">
          <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-1.5">
            <Shield className="w-3.5 h-3.5" /> Live Market Risk
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-4 w-3/4" />
          <Skeleton className="h-4 w-1/2" />
        </CardContent>
      </Card>
    );
  }

  const m = data;
  const details = m?.details;

  // Not yet available (bot hasn't run microstructure yet)
  if (!m?.available || !details) {
    return (
      <Card className="border-border/50 bg-card/50 shadow-none">
        <CardHeader className="pb-2">
          <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-1.5">
            <Shield className="w-3.5 h-3.5" /> Live Market Risk
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="flex items-center gap-2 text-muted-foreground text-xs py-4 justify-center">
            <Info className="w-4 h-4" />
            <span>Microstructure engine not yet active — start the bot to populate data</span>
          </div>
        </CardContent>
      </Card>
    );
  }

  const envScore  = m.env_score ?? 0;
  const envGrade  = m.env_grade ?? "N/A";
  const envColor  = m.env_grade_color ?? "amber";
  const safeMode  = m.safety_mode;
  const blocked   = m.hard_block;

  const op  = details.open_protect;
  const sa  = details.spread_anomaly;
  const ls  = details.liquidity_sweep;
  const fb  = details.false_breakout;
  const vs  = details.volatility_shock;
  const si  = details.session_intel;
  const es  = details.env_score;

  const penalties = es?.penalties ?? {};

  return (
    <Card className={`border-border/50 bg-card/50 shadow-none ${blocked ? "border-red-500/40" : ""}`}>
      <CardHeader className="pb-2 flex flex-row items-center justify-between">
        <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-1.5">
          <Shield className="w-3.5 h-3.5" /> Live Market Risk
        </CardTitle>
        <div className="flex items-center gap-1.5">
          {blocked && (
            <Badge className="text-[9px] bg-red-500/20 text-red-400 border-red-500/30 border">
              BLOCKED
            </Badge>
          )}
          {safeMode && <SafeModeBadge mode={safeMode.mode} />}
        </div>
      </CardHeader>

      <CardContent className="space-y-4">

        {/* ── Hard block banner ── */}
        {blocked && (
          <div className="flex items-start gap-2 px-3 py-2 rounded-md border border-red-500/30 bg-red-500/10">
            <XCircle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
            <div>
              <div className="text-[11px] font-bold text-red-400">Trading Blocked by Microstructure</div>
              <div className="text-[10px] text-red-300/80 mt-0.5">{m.block_reason}</div>
            </div>
          </div>
        )}

        {/* ── Warnings ── */}
        {m.warnings.length > 0 && !blocked && (
          <div className="space-y-1">
            {m.warnings.map((w, i) => (
              <div key={i} className="flex items-center gap-1.5 text-[10px] text-amber-400 bg-amber-500/5 border border-amber-500/15 rounded px-2 py-1">
                <AlertTriangle className="w-3 h-3 shrink-0" />
                <span>{w}</span>
              </div>
            ))}
          </div>
        )}

        {/* ── Score + mode row ── */}
        <div className="flex items-center gap-4">
          <EnvScoreRing score={envScore} grade={envGrade} color={envColor} />
          <div className="flex-1 space-y-2">
            <div>
              <div className="text-[9px] text-muted-foreground uppercase tracking-widest mb-0.5">
                Market Quality
              </div>
              <div className="text-[11px] text-foreground/80">
                {envGrade} environment
                {envScore >= 65
                  ? " — conditions favourable for trading"
                  : envScore >= 35
                  ? " — proceed with caution"
                  : " — avoid new positions"}
              </div>
            </div>
            {safeMode && (
              <div>
                <div className="text-[9px] text-muted-foreground mb-0.5">Confidence Gate</div>
                <div className="text-[11px] font-mono text-foreground/80">
                  Min: <span className="text-amber-400 font-bold">{m.min_confidence}</span>/100
                  &nbsp;·&nbsp;Lot mult: <span className="text-blue-400">{safeMode.lot_mult}×</span>
                </div>
              </div>
            )}
            {m.timestamp_utc && (
              <div className="flex items-center gap-1 text-[9px] text-muted-foreground">
                <Clock className="w-2.5 h-2.5" />
                {m.timestamp_utc}
              </div>
            )}
          </div>
        </div>

        {/* ── Engine rows ── */}
        <div className="border border-border/30 rounded-md px-3 py-1">
          <div className="text-[9px] text-muted-foreground uppercase tracking-widest mb-1 pt-1">
            Protection Engines
          </div>

          <EngineRow
            icon={<Clock className="w-3.5 h-3.5" />}
            label="Open Market Protection"
            ok={!op.active}
            risk={op.active ? "ELEVATED" : "LOW"}
            detail={op.active
              ? `Active — ${safeNum(op.remaining_minutes, 0)}m remaining (conf +${op.confidence_boost})`
              : "Inactive — market stabilised"}
            penalty={penalties.open_protection ?? 0}
          />

          <EngineRow
            icon={<BarChart2 className="w-3.5 h-3.5" />}
            label="Spread Anomaly"
            ok={!sa.anomaly}
            risk={sa.explosion ? "HIGH" : sa.spike_rate ? "ELEVATED" : "LOW"}
            detail={sa.description}
            penalty={penalties.spread_anomaly ?? 0}
          />

          <EngineRow
            icon={<Eye className="w-3.5 h-3.5" />}
            label="Liquidity Sweep"
            ok={!ls.sweep_detected}
            risk={ls.manipulation_risk as "LOW" | "MODERATE" | "ELEVATED" | "HIGH"}
            detail={ls.description}
            penalty={penalties.liquidity_sweep ?? 0}
          />

          <EngineRow
            icon={<TrendingUp className="w-3.5 h-3.5" />}
            label="False Breakout Shield"
            ok={!fb.trap_detected}
            risk={fb.trap_detected ? "HIGH" : "LOW"}
            detail={fb.description}
            penalty={penalties.false_breakout ?? 0}
          />

          <EngineRow
            icon={<Zap className="w-3.5 h-3.5" />}
            label="Volatility Shock"
            ok={!vs.shock_detected && !vs.gap_detected}
            risk={vs.shock_detected ? "HIGH" : vs.stabilizing ? "MODERATE" : "LOW"}
            detail={vs.description + (vs.atr_ratio ? ` (ATR ×${safeNum(vs.atr_ratio, 2)})` : "")}
            penalty={penalties.volatility_shock ?? 0}
          />

          <EngineRow
            icon={<Activity className="w-3.5 h-3.5" />}
            label="Session Intelligence"
            ok={si.liquidity_quality !== "VERY_LOW" && !si.in_transition}
            risk={si.liquidity_quality === "VERY_LOW" ? "HIGH" : si.liquidity_quality === "LOW" ? "MODERATE" : "LOW"}
            detail={si.description}
            penalty={penalties.session_quality ?? 0}
          />
        </div>

        {/* ── Penalty breakdown ── */}
        {es && es.total_penalty > 0 && (
          <div className="border border-border/30 rounded-md px-3 py-2 space-y-1.5">
            <div className="text-[9px] text-muted-foreground uppercase tracking-widest mb-1">
              Score Deductions — {safeNum(es.total_penalty, 0)}pt total
            </div>
            {Object.entries(penalties)
              .filter(([, v]) => v > 0)
              .sort(([, a], [, b]) => b - a)
              .map(([k, v]) => (
                <PenaltyBar
                  key={k}
                  label={k.replace(/_/g, " ")}
                  value={v}
                />
              ))}
          </div>
        )}

        {/* ── Session + spread info ── */}
        <div className="grid grid-cols-3 gap-2">
          <div className="text-center px-2 py-1.5 rounded border border-border/30 bg-background/30">
            <div className="text-[9px] text-muted-foreground">Session</div>
            <div className="text-[10px] font-mono text-foreground/80 truncate">
              {si.session_type?.replace(/_/g, " ") ?? "--"}
            </div>
          </div>
          <div className="text-center px-2 py-1.5 rounded border border-border/30 bg-background/30">
            <div className="text-[9px] text-muted-foreground">Liquidity</div>
            <div className={`text-[10px] font-mono font-bold ${
              si.liquidity_quality === "PEAK" ? "text-emerald-400" :
              si.liquidity_quality === "HIGH" ? "text-blue-400" :
              si.liquidity_quality === "LOW"  ? "text-amber-400" : "text-red-400"
            }`}>
              {si.liquidity_quality ?? "--"}
            </div>
          </div>
          <div className="text-center px-2 py-1.5 rounded border border-border/30 bg-background/30">
            <div className="text-[9px] text-muted-foreground">Spread Base</div>
            <div className="text-[10px] font-mono text-foreground/80">
              {m.spread_baseline != null ? `${safeNum(m.spread_baseline, 1)}pt` : "--"}
            </div>
          </div>
        </div>

      </CardContent>
    </Card>
  );
}
