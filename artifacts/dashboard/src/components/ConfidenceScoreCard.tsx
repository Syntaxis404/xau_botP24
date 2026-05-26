// ─────────────────────────────────────────────────────────────────────────────
// ConfidenceScoreCard — real-time entry confidence engine.
//
// Composite score 0-100 derived from:
//   · Signal quality filters (composite_score)       40 %
//   · Cycle decision setup + signal scores           30 %
//   · AI trade filter probability                    20 %
//   · Adaptive trade score gate                      10 %
//
// Also tracks a rolling 20-entry history and shows winner/loser averages.
// ─────────────────────────────────────────────────────────────────────────────

import { useMemo, useRef, useEffect, memo } from "react";
import { useShallow } from "zustand/react/shallow";
import { useBotStore } from "@/store/botStore";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { TrendingUp, TrendingDown, Minus, Target, Brain, Zap, BarChart2, Shield, Layers } from "lucide-react";
import { safeNum, safeClamp } from "@/lib/fmt";

// ── Score history entry ───────────────────────────────────────────────────────

interface HistoryEntry {
  ts:     number;
  score:  number;
  signal: string | null;
}

// ── Factor row ────────────────────────────────────────────────────────────────

interface FactorRowProps {
  label:  string;
  value:  number | null;
  weight: number;
  icon:   React.ReactNode;
  note?:  string;
}

function FactorRow({ label, value, weight, icon, note }: FactorRowProps) {
  const v = value ?? 0;
  const weighted = Math.round(v * weight);
  const color =
    v >= 75 ? "text-emerald-400" :
    v >= 50 ? "text-amber-400"  : "text-red-400";

  return (
    <div className="flex items-center gap-2 py-1.5 border-b border-border/20 last:border-0">
      <span className="text-muted-foreground shrink-0">{icon}</span>
      <div className="flex-1 min-w-0">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] text-gray-400 truncate">{label}</span>
          <div className="flex items-center gap-1.5 shrink-0">
            <span className={`text-[11px] font-mono font-semibold ${color}`}>
              {value != null ? value.toFixed(0) : "--"}
            </span>
            <span className="text-[9px] text-muted-foreground">→{weighted}pts</span>
          </div>
        </div>
        <div className="h-1 mt-1 rounded-full bg-muted/30 overflow-hidden">
          <div
            className={`h-full rounded-full transition-all ${
              v >= 75 ? "bg-emerald-500" :
              v >= 50 ? "bg-amber-500"   : "bg-red-500"
            }`}
            style={{ width: `${Math.min(100, Math.max(0, v))}%` }}
          />
        </div>
        {note && <div className="text-[9px] text-muted-foreground/60 mt-0.5 truncate">{note}</div>}
      </div>
    </div>
  );
}

// ── Large score ring ──────────────────────────────────────────────────────────

function ScoreRing({ score }: { score: number | null | undefined }) {
  const r     = 44;
  const circ  = 2 * Math.PI * r;
  const pct   = safeClamp(score, 0, 100);
  const filled = (pct / 100) * circ;

  const color =
    pct >= 75 ? "#10b981" :
    pct >= 50 ? "#f59e0b" : "#ef4444";

  return (
    <div className="relative w-28 h-28 flex items-center justify-center shrink-0">
      <svg className="absolute inset-0 -rotate-90" viewBox="0 0 100 100">
        <circle cx="50" cy="50" r={r} stroke="#1f2937" strokeWidth="7" fill="none" />
        <circle
          cx="50" cy="50" r={r}
          stroke={color} strokeWidth="7" fill="none"
          strokeDasharray={`${filled} ${circ}`}
          strokeLinecap="round"
          style={{ transition: "stroke-dasharray 0.6s ease" }}
        />
      </svg>
      <div className="flex flex-col items-center">
        <span className="text-3xl font-bold leading-none" style={{ color }}>
          {safeNum(pct, 0)}
        </span>
        <span className="text-[10px] text-muted-foreground mt-0.5">/100</span>
      </div>
    </div>
  );
}

// ── Mini history bar ──────────────────────────────────────────────────────────

function HistoryBar({ history }: { history: HistoryEntry[] }) {
  if (history.length === 0) return null;
  return (
    <div className="flex items-end gap-0.5 h-8">
      {history.slice(-20).map((e, i) => {
        const safeScore = safeClamp(e.score, 0, 100);
        const h = Math.max(4, (safeScore / 100) * 32);
        const color =
          safeScore >= 75 ? "bg-emerald-500" :
          safeScore >= 50 ? "bg-amber-500"   : "bg-red-500";
        return (
          <div
            key={i}
            title={`${safeNum(e.score, 0)} — ${e.signal ?? "—"}`}
            className={`w-full rounded-sm opacity-80 hover:opacity-100 transition-opacity ${color}`}
            style={{ height: `${h}px`, flex: "1 1 0" }}
          />
        );
      })}
    </div>
  );
}

// ── Main component ─────────────────────────────────────────────────────────────

function ConfidenceScoreCard() {
  const { signalQuality, cycleDecision, aiState, adaptive } =
    useBotStore(useShallow(s => ({
      signalQuality: s.signalQuality,
      cycleDecision: s.cycleDecision,
      aiState:       s.aiState,
      adaptive:      s.adaptive,
    })));

  // ── Factor scores (normalized 0–100) ────────────────────────────────────────
  const sqScore    = signalQuality?.composite_score ?? null;
  const setupScore = cycleDecision?.setup_score     ?? null;
  const sigScore   = cycleDecision?.signal_score    ?? null;
  const aiScore    = aiState?.trade_filter?.probability_score != null
    ? aiState.trade_filter.probability_score * 100
    : null;
  const adaptScore = adaptive?.trade_score != null
    ? Math.min(100, Math.max(0, adaptive.trade_score))
    : null;

  // Cycle score = average of setup + signal (both on 0-100 scale)
  const cycleScore = setupScore != null && sigScore != null
    ? (setupScore * 0.5 + sigScore * 0.5)
    : setupScore ?? sigScore ?? null;

  // ── Weighted composite ───────────────────────────────────────────────────────
  const composite = useMemo(() => {
    let total = 0; let wSum = 0;
    const add = (v: number | null, w: number) => {
      if (v != null) { total += v * w; wSum += w; }
    };
    add(sqScore,    0.40);
    add(cycleScore, 0.30);
    add(aiScore,    0.20);
    add(adaptScore, 0.10);
    return wSum > 0 ? Math.round(total / wSum) : null;
  }, [sqScore, cycleScore, aiScore, adaptScore]);

  // ── Grade + label ────────────────────────────────────────────────────────────
  const score  = composite ?? 0;
  const grade  =
    score >= 80 ? "HIGH CONFIDENCE"    :
    score >= 65 ? "GOOD SETUP"         :
    score >= 50 ? "MEDIUM QUALITY"     :
    score >= 35 ? "LOW QUALITY SIGNAL" : "VERY WEAK SIGNAL";

  const gradeColor =
    score >= 80 ? "text-emerald-400" :
    score >= 65 ? "text-emerald-400" :
    score >= 50 ? "text-amber-400"   : "text-red-400";

  const signal = cycleDecision?.signal ?? signalQuality?.signal ?? null;

  const SignalIcon =
    signal === "BUY"  ? TrendingUp  :
    signal === "SELL" ? TrendingDown : Minus;

  const signalColor =
    signal === "BUY"  ? "text-emerald-400" :
    signal === "SELL" ? "text-red-400"      : "text-muted-foreground";

  // ── Rolling history ──────────────────────────────────────────────────────────
  const historyRef = useRef<HistoryEntry[]>([]);
  const lastScore  = useRef<number | null>(null);

  useEffect(() => {
    if (composite == null) return;
    if (composite === lastScore.current) return;
    lastScore.current = composite;
    historyRef.current = [
      ...historyRef.current.slice(-19),
      { ts: Date.now(), score: composite, signal },
    ];
  }, [composite, signal]);

  const history = historyRef.current;

  // ── Avg winners vs losers ────────────────────────────────────────────────────
  const avgWin  = aiState?.optimization?.avg_win_score  ?? null;
  const avgLoss = aiState?.optimization?.avg_loss_score ?? null;

  const hasData = composite != null;

  // ── Threshold / calibration data ────────────────────────────────────────────
  const minRequired = adaptive?.min_score_required ?? null;

  return (
    <Card className="border-border/50 bg-card/50 shadow-none">
      <CardHeader className="pb-2 flex flex-row items-start justify-between">
        <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-2">
          <Target className="w-3.5 h-3.5" />
          Entry Confidence Score
        </CardTitle>
        <div className={`${hasData ? "block" : "hidden"}`}>
          <Badge
            variant="outline"
            className={`text-[9px] px-1.5 py-0 gap-0.5 ${signalColor} border-current/20 bg-current/5`}
          >
            <SignalIcon className={`w-2.5 h-2.5 ${signalColor}`} />
            {signal ?? "NO SIGNAL"}
          </Badge>
        </div>
      </CardHeader>

      <CardContent>
        <div className={hasData ? "space-y-4" : "hidden"}>

          {/* Score ring + grade */}
          <div className="flex items-center gap-4">
            <ScoreRing score={score} />
            <div className="flex-1 min-w-0">
              <div className={`text-lg font-bold ${gradeColor} leading-tight`}>
                {grade}
              </div>
              <div className={`text-sm font-mono font-bold ${gradeColor} mt-1`}>
                {signal === "BUY" ? "↑ BUY" : signal === "SELL" ? "↓ SELL" : "— NO TRADE"}
              </div>
              {minRequired != null && (
                <div className="text-[10px] text-muted-foreground mt-1.5">
                  Min required: <span className="font-mono text-gray-300">{safeNum(minRequired, 0)}</span>
                  {score >= minRequired
                    ? <span className="text-emerald-400 ml-1">✓ Gate passed</span>
                    : <span className="text-red-400 ml-1">✗ Below threshold</span>}
                </div>
              )}
            </div>
          </div>

          {/* Factor breakdown */}
          <div>
            <div className="text-[10px] text-muted-foreground uppercase tracking-widest mb-2">
              Score Factors
            </div>
            <FactorRow
              icon={<BarChart2 className="w-3.5 h-3.5" />}
              label="Signal Quality Filters"
              value={sqScore}
              weight={0.40}
              note="RSI, EMA, ATR, session, fakeout"
            />
            <FactorRow
              icon={<Layers className="w-3.5 h-3.5" />}
              label="Cycle Decision Score"
              value={cycleScore}
              weight={0.30}
              note="Setup quality + signal filter"
            />
            <FactorRow
              icon={<Brain className="w-3.5 h-3.5" />}
              label="AI Probability Score"
              value={aiScore}
              weight={0.20}
              note="Local AI trade approval"
            />
            <FactorRow
              icon={<Zap className="w-3.5 h-3.5" />}
              label="Adaptive Gate Score"
              value={adaptScore}
              weight={0.10}
              note="Dynamic threshold based on performance"
            />
          </div>

          {/* AI additional info */}
          <div className={`${aiState?.trade_filter?.recommendation ? "block" : "hidden"}`}>
            <div className="flex items-start gap-2 px-3 py-2 rounded-md border border-blue-500/15 bg-blue-500/5 text-[11px] text-blue-300">
              <Shield className="w-3 h-3 shrink-0 mt-0.5" />
              <span>{aiState?.trade_filter?.recommendation}</span>
            </div>
          </div>

          {/* Winner vs loser averages */}
          <div className={`${avgWin != null || avgLoss != null ? "grid grid-cols-2 gap-3" : "hidden"}`}>
            <div className="text-center px-3 py-2 rounded-md border border-emerald-500/15 bg-emerald-500/5">
              <div className="text-[10px] text-muted-foreground">Avg Score Winners</div>
              <div className="text-base font-bold text-emerald-400 font-mono">
                {safeNum(avgWin, 0)}
              </div>
            </div>
            <div className="text-center px-3 py-2 rounded-md border border-red-500/15 bg-red-500/5">
              <div className="text-[10px] text-muted-foreground">Avg Score Losers</div>
              <div className="text-base font-bold text-red-400 font-mono">
                {safeNum(avgLoss, 0)}
              </div>
            </div>
          </div>

          {/* History chart */}
          <div className={`${history.length > 1 ? "block" : "hidden"}`}>
            <div className="text-[10px] text-muted-foreground uppercase tracking-widest mb-2">
              Score History ({history.length} cycles)
            </div>
            <HistoryBar history={history} />
          </div>

        </div>

        {/* No data yet */}
        <div className={hasData ? "hidden" : "block"}>
          <Skeleton className="h-28 w-full" />
        </div>
      </CardContent>
    </Card>
  );
}

export default memo(ConfidenceScoreCard);
