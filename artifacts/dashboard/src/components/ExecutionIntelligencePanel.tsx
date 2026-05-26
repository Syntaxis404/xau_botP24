import { useBotStore } from '@/store/botStore';
import type {
  ExecutionIntelligenceData, ExecDecision, ExecGrade, RiskLevel,
  EISpreadComponent, EIVolatilityComponent, EITickVelocityComponent,
  EISpikeRiskComponent, EISessionRiskComponent, EILatencyComponent,
} from '@/types/bot';

// ── Helpers ───────────────────────────────────────────────────────────────────

function fmtTs(ts: string | null): string {
  if (!ts) return '—';
  try {
    return new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch { return ts; }
}

function riskColor(level: RiskLevel | string): string {
  switch (level) {
    case 'VERY_LOW':  return 'text-emerald-400';
    case 'LOW':       return 'text-green-400';
    case 'MEDIUM':    return 'text-yellow-400';
    case 'HIGH':      return 'text-orange-400';
    case 'VERY_HIGH': return 'text-red-400';
    case 'CRITICAL':  return 'text-red-500';
    default:          return 'text-zinc-400';
  }
}

function riskBg(level: RiskLevel | string): string {
  switch (level) {
    case 'VERY_LOW':  return 'bg-emerald-500/20 border-emerald-500/30';
    case 'LOW':       return 'bg-green-500/20 border-green-500/30';
    case 'MEDIUM':    return 'bg-yellow-500/20 border-yellow-500/30';
    case 'HIGH':      return 'bg-orange-500/20 border-orange-500/30';
    case 'VERY_HIGH': return 'bg-red-500/20 border-red-500/30';
    case 'CRITICAL':  return 'bg-red-600/30 border-red-600/40';
    default:          return 'bg-zinc-700/30 border-zinc-600/30';
  }
}

function decisionConfig(d: ExecDecision): { label: string; color: string; bg: string; icon: string } {
  switch (d) {
    case 'PREMIUM_EXECUTE': return { label: 'PREMIUM EXECUTE', color: 'text-emerald-300', bg: 'bg-emerald-500/20 border-emerald-500/40', icon: '✦' };
    case 'EXECUTE':         return { label: 'EXECUTE',         color: 'text-green-400',   bg: 'bg-green-500/20 border-green-500/40',    icon: '▶' };
    case 'WAIT':            return { label: 'WAIT / CONFIRM',  color: 'text-yellow-400',  bg: 'bg-yellow-500/20 border-yellow-500/40',  icon: '◷' };
    case 'REDUCE_LOT':      return { label: 'REDUCE LOT ×0.5', color: 'text-orange-400',  bg: 'bg-orange-500/20 border-orange-500/40',  icon: '▼' };
    case 'CANCEL':          return { label: 'CANCEL ENTRY',    color: 'text-red-400',     bg: 'bg-red-500/20 border-red-500/40',        icon: '✕' };
    case 'PROTECT_MODE':    return { label: 'PROTECT MODE',    color: 'text-red-300',     bg: 'bg-red-600/30 border-red-600/50',        icon: '🛡' };
    default:                return { label: 'UNKNOWN',         color: 'text-zinc-400',    bg: 'bg-zinc-700/30 border-zinc-600/30',      icon: '?' };
  }
}

function gradeConfig(g: ExecGrade): { color: string; ring: string } {
  switch (g) {
    case 'PREMIUM':  return { color: '#10b981', ring: '#10b981' };
    case 'GOOD':     return { color: '#22c55e', ring: '#22c55e' };
    case 'FAIR':     return { color: '#eab308', ring: '#eab308' };
    case 'POOR':     return { color: '#f97316', ring: '#f97316' };
    case 'CRITICAL': return { color: '#ef4444', ring: '#ef4444' };
    case 'PROTECT':  return { color: '#dc2626', ring: '#dc2626' };
    default:         return { color: '#71717a', ring: '#52525b' };
  }
}

// ── Score Gauge ───────────────────────────────────────────────────────────────

function ScoreGauge({ score, grade }: { score: number | null; grade: ExecGrade }) {
  const s    = score ?? 0;
  const cfg  = gradeConfig(grade);
  const r    = 40;
  const cx   = 52;
  const cy   = 52;
  const circ = 2 * Math.PI * r;
  // 270° arc (135° to 135°+270°)
  const arcLen  = (circ * 270) / 360;
  const dashOff = arcLen - (s / 100) * arcLen;
  const rot     = 135;

  return (
    <div className="flex flex-col items-center gap-1">
      <svg width={104} height={90} viewBox="0 0 104 90" className="overflow-visible">
        {/* Track */}
        <circle cx={cx} cy={cy} r={r} fill="none" stroke="#27272a" strokeWidth={8}
          strokeDasharray={`${arcLen} ${circ - arcLen}`}
          strokeDashoffset={0}
          transform={`rotate(${rot} ${cx} ${cy})`}
          strokeLinecap="round"
        />
        {/* Value */}
        <circle cx={cx} cy={cy} r={r} fill="none" stroke={cfg.color} strokeWidth={8}
          strokeDasharray={`${arcLen - dashOff} ${circ - (arcLen - dashOff)}`}
          strokeDashoffset={0}
          transform={`rotate(${rot} ${cx} ${cy})`}
          strokeLinecap="round"
          style={{ transition: 'stroke-dasharray 0.5s ease', filter: `drop-shadow(0 0 6px ${cfg.color}60)` }}
        />
        {/* Score text */}
        <text x={cx} y={cy - 3} textAnchor="middle" fill={cfg.color} fontSize={20} fontWeight={700}
          fontFamily="monospace">
          {score !== null ? s : '—'}
        </text>
        <text x={cx} y={cy + 14} textAnchor="middle" fill="#a1a1aa" fontSize={9} fontFamily="sans-serif">
          / 100
        </text>
      </svg>
      <span className="text-[10px] font-bold tracking-widest" style={{ color: cfg.color }}>
        {grade}
      </span>
    </div>
  );
}

// ── Score Bar for sub-components ──────────────────────────────────────────────

function ScoreBar({
  label, score, maxScore, risk, detail, extra,
}: {
  label: string;
  score: number | null;
  maxScore: number;
  risk: RiskLevel | string;
  detail: string;
  extra?: string;
}) {
  const pct  = score !== null ? Math.round((score / maxScore) * 100) : 0;
  const cfg  = gradeConfig(
    pct >= 85 ? 'PREMIUM' : pct >= 70 ? 'GOOD' : pct >= 55 ? 'FAIR' : pct >= 35 ? 'POOR' : 'CRITICAL'
  );

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <span className="text-[10px] font-semibold text-zinc-300 uppercase tracking-wider">{label}</span>
        <div className="flex items-center gap-2">
          {extra && <span className="text-[10px] text-zinc-400 font-mono">{extra}</span>}
          <span className={`text-[10px] font-mono ${riskColor(risk)}`}>{risk}</span>
          <span className="text-[10px] font-mono text-zinc-200">
            {score !== null ? score : '—'}/{maxScore}
          </span>
        </div>
      </div>
      <div className="h-1.5 bg-zinc-800 rounded-full overflow-hidden">
        <div
          className="h-full rounded-full transition-all duration-500"
          style={{ width: `${pct}%`, backgroundColor: cfg.color, boxShadow: `0 0 6px ${cfg.color}60` }}
        />
      </div>
      <p className="text-[10px] text-zinc-500 leading-tight">{detail}</p>
    </div>
  );
}

// ── Component Detail Cards ────────────────────────────────────────────────────

function SpreadCard({ c }: { c: EISpreadComponent }) {
  return (
    <ScoreBar
      label="Spread"
      score={c.score}
      maxScore={c.max_score}
      risk={c.risk_level}
      detail={c.detail}
      extra={c.current_spread !== null ? `${c.current_spread}pts` : undefined}
    />
  );
}

function VolatilityCard({ c }: { c: EIVolatilityComponent }) {
  return (
    <ScoreBar
      label="Volatility (ATR)"
      score={c.score}
      maxScore={c.max_score}
      risk={c.risk_level}
      detail={c.detail}
      extra={c.atr_ratio !== null ? `×${c.atr_ratio.toFixed(2)}` : undefined}
    />
  );
}

function TickCard({ c }: { c: EITickVelocityComponent }) {
  return (
    <ScoreBar
      label="Tick Velocity"
      score={c.score}
      maxScore={c.max_score}
      risk={c.risk_level}
      detail={c.detail}
      extra={c.velocity !== 'UNKNOWN' ? c.velocity : undefined}
    />
  );
}

function SpikeCard({ c }: { c: EISpikeRiskComponent }) {
  return (
    <ScoreBar
      label="Spike Risk"
      score={c.score}
      maxScore={c.max_score}
      risk={c.risk_level}
      detail={c.detail}
      extra={c.detected ? (c.spike_type ?? 'DETECTED') : 'CLEAR'}
    />
  );
}

function SessionCard({ c }: { c: EISessionRiskComponent }) {
  return (
    <ScoreBar
      label="Session Risk"
      score={c.score}
      maxScore={c.max_score}
      risk={c.risk_level}
      detail={c.detail}
      extra={c.session ?? undefined}
    />
  );
}

function LatencyCard({ c }: { c: EILatencyComponent }) {
  return (
    <ScoreBar
      label="Bridge Latency"
      score={c.score}
      maxScore={c.max_score}
      risk={c.risk_level}
      detail={c.detail}
      extra={c.estimated_ms !== null ? `~${c.estimated_ms}ms` : undefined}
    />
  );
}

// ── Liquidity Badge ───────────────────────────────────────────────────────────

function LiquidityBadge({ tier, slippage }: { tier: string; slippage: string }) {
  const colors: Record<string, string> = {
    VERY_HIGH: 'text-emerald-400 border-emerald-500/40 bg-emerald-500/10',
    HIGH:      'text-green-400 border-green-500/40 bg-green-500/10',
    MEDIUM:    'text-yellow-400 border-yellow-500/40 bg-yellow-500/10',
    LOW:       'text-orange-400 border-orange-500/40 bg-orange-500/10',
    VERY_LOW:  'text-red-400 border-red-500/40 bg-red-500/10',
    UNKNOWN:   'text-zinc-400 border-zinc-600/40 bg-zinc-700/20',
  };
  const slipColors: Record<string, string> = {
    MINIMAL:  'text-emerald-400',
    LOW:      'text-green-400',
    MODERATE: 'text-yellow-400',
    HIGH:     'text-orange-400',
    SEVERE:   'text-red-400',
    UNKNOWN:  'text-zinc-400',
  };
  return (
    <div className="flex items-center gap-3">
      <div className={`px-2 py-0.5 rounded border text-[10px] font-bold tracking-wider ${colors[tier] ?? colors.UNKNOWN}`}>
        {tier.replace('_', ' ')} LIQUIDITY
      </div>
      <span className={`text-[10px] font-mono ${slipColors[slippage] ?? slipColors.UNKNOWN}`}>
        Slippage: {slippage}
      </span>
    </div>
  );
}

// ── Main Panel ────────────────────────────────────────────────────────────────

export default function ExecutionIntelligencePanel() {
  const data = useBotStore(s => s.execIntelligence) as ExecutionIntelligenceData | null;

  const noData = !data || data.execution_score === null;
  const score  = data?.execution_score ?? null;
  const grade  = (data?.score_grade ?? 'UNKNOWN') as ExecGrade;
  const dec    = (data?.decision ?? 'UNKNOWN') as ExecDecision;
  const decCfg = decisionConfig(dec);
  const stale  = data?._stale;

  const cmp = data?.components;
  const liq = data?.liquidity;
  const mc  = data?.market_conditions;

  return (
    <div className="bg-zinc-900 border border-zinc-700/60 rounded-xl p-4 space-y-4">

      {/* ── Header ──────────────────────────────────────────────────────────── */}
      <div className="flex items-start justify-between">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-[10px] font-bold tracking-[0.2em] text-zinc-500 uppercase">
              Live Execution Intelligence
            </span>
            {stale && (
              <span className="text-[9px] bg-yellow-500/20 text-yellow-400 border border-yellow-500/30 px-1.5 py-0.5 rounded font-medium">
                STALE
              </span>
            )}
          </div>
          <p className="text-[10px] text-zinc-600 mt-0.5">
            Last assessed: {fmtTs(data?.timestamp ?? null)}
            {data?.signal ? ` · Signal: ${data.signal}` : ''}
            {data?.price ? ` · $${data.price.toFixed(2)}` : ''}
          </p>
        </div>
        {/* Decision badge */}
        <div className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg border ${decCfg.bg}`}>
          <span className="text-base leading-none">{decCfg.icon}</span>
          <span className={`text-[11px] font-bold tracking-wide ${decCfg.color}`}>{decCfg.label}</span>
        </div>
      </div>

      {/* ── Score + Decision Reason ──────────────────────────────────────────── */}
      <div className="flex items-center gap-6">
        <ScoreGauge score={score} grade={grade} />

        <div className="flex-1 space-y-3">
          {/* Decision reason */}
          <div className={`rounded-lg border px-3 py-2 ${decCfg.bg}`}>
            <p className={`text-[11px] font-semibold ${decCfg.color}`}>{data?.decision_reason ?? 'Engine not yet active'}</p>
          </div>

          {/* Protect mode alert */}
          {data?.protect_mode_active && (
            <div className="bg-red-900/30 border border-red-600/50 rounded-lg px-3 py-2 flex items-start gap-2">
              <span className="text-red-400 text-sm mt-0.5">🛡</span>
              <div>
                <p className="text-[11px] font-bold text-red-300">PROTECT MODE ACTIVE</p>
                <p className="text-[10px] text-red-400 mt-0.5">{data.protect_mode_reason}</p>
              </div>
            </div>
          )}

          {/* Lot factor badge */}
          {!noData && data?.lot_factor != null && (
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-[10px] text-zinc-500">Lot factor:</span>
              <span className={`text-[11px] font-bold font-mono ${
                data.lot_factor >= 1.15 ? 'text-emerald-400' :
                data.lot_factor >= 0.9  ? 'text-green-400'   :
                data.lot_factor > 0     ? 'text-orange-400'  :
                                          'text-red-400'
              }`}>
                ×{data.lot_factor.toFixed(2)}
                {data.lot_factor >= 1.15 ? ' (BOOSTED)' : data.lot_factor < 1 && data.lot_factor > 0 ? ' (REDUCED)' : data.lot_factor === 0 ? ' (BLOCKED)' : ' (NORMAL)'}
              </span>
            </div>
          )}
        </div>
      </div>

      {/* ── Threshold reference ──────────────────────────────────────────────── */}
      <div className="flex items-center gap-0 rounded-lg overflow-hidden border border-zinc-700/40 text-[9px] font-bold tracking-widest">
        {[
          { label: '0–39 BLOCK', color: 'bg-red-900/50 text-red-400', active: score !== null && score < 40 },
          { label: '40–54 REDUCE', color: 'bg-orange-900/50 text-orange-400', active: score !== null && score >= 40 && score < 55 },
          { label: '55–69 WAIT', color: 'bg-yellow-900/50 text-yellow-400', active: score !== null && score >= 55 && score < 70 },
          { label: '70–84 EXECUTE', color: 'bg-green-900/50 text-green-400', active: score !== null && score >= 70 && score < 85 },
          { label: '85–100 PREMIUM', color: 'bg-emerald-900/50 text-emerald-400', active: score !== null && score >= 85 },
        ].map(t => (
          <div key={t.label}
            className={`flex-1 text-center py-1.5 transition-all ${t.color} ${t.active ? 'ring-inset ring-2 ring-white/20 brightness-125' : 'opacity-50'}`}>
            {t.label}
          </div>
        ))}
      </div>

      {/* ── Sub-component breakdown ──────────────────────────────────────────── */}
      {cmp && (
        <div className="space-y-2.5">
          <p className="text-[10px] font-bold text-zinc-500 uppercase tracking-widest">Component Breakdown</p>
          <div className="grid grid-cols-1 gap-2.5">
            <SpreadCard    c={cmp.spread} />
            <VolatilityCard c={cmp.volatility} />
            <TickCard      c={cmp.tick_velocity} />
            <SpikeCard     c={cmp.spike_risk} />
            <SessionCard   c={cmp.session_risk} />
            <LatencyCard   c={cmp.latency} />
          </div>
        </div>
      )}

      {/* ── Market Conditions + Liquidity ───────────────────────────────────── */}
      {(mc || liq) && (
        <div className="bg-zinc-800/40 border border-zinc-700/40 rounded-lg p-3 space-y-2">
          <p className="text-[10px] font-bold text-zinc-500 uppercase tracking-widest">Market Conditions</p>
          <div className="grid grid-cols-3 gap-x-4 gap-y-1.5 text-[10px]">
            {[
              ['Session',    mc?.session],
              ['Regime',     mc?.regime],
              ['Volatility', mc?.volatility],
              ['Spread',     mc?.spread_pts != null ? `${mc.spread_pts} pts` : null],
              ['ATR',        mc?.atr != null ? mc.atr.toFixed(2) : null],
              ['ATR Ratio',  mc?.atr_ratio != null ? `×${mc.atr_ratio.toFixed(2)}` : null],
              ['RSI (5m)',   mc?.rsi_5m != null ? mc.rsi_5m.toFixed(1) : null],
              ['UTC Hour',   mc?.utc_hour != null ? `${mc.utc_hour}:00` : null],
              ['Liquidity',  liq?.liquidity_tier ?? null],
            ].map(([k, v]) => (
              <div key={k as string}>
                <span className="text-zinc-600">{k}:</span>{' '}
                <span className="text-zinc-300 font-mono">{v ?? '—'}</span>
              </div>
            ))}
          </div>
          {liq && (
            <LiquidityBadge tier={liq.liquidity_tier} slippage={liq.slippage_risk} />
          )}
          {liq?.depth_description && (
            <p className="text-[10px] text-zinc-500 italic">{liq.depth_description}</p>
          )}
        </div>
      )}

      {/* ── Risk Factors ──────────────────────────────────────────────────────── */}
      {data?.risk_factors && data.risk_factors.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-[10px] font-bold text-zinc-500 uppercase tracking-widest">Active Risk Factors</p>
          <div className="space-y-1">
            {data.risk_factors.map((rf, i) => (
              <div key={i} className="flex items-start gap-2 text-[10px] text-orange-300">
                <span className="text-orange-500 mt-0.5">⚠</span>
                <span>{rf}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* ── Recommendations ───────────────────────────────────────────────────── */}
      {data?.recommendations && data.recommendations.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-[10px] font-bold text-zinc-500 uppercase tracking-widest">Recommendations</p>
          <div className="space-y-1">
            {data.recommendations.map((r, i) => (
              <div key={i} className="flex items-start gap-2 text-[10px] text-zinc-400">
                <span className="text-zinc-600 mt-0.5">›</span>
                <span>{r}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* ── Empty state ───────────────────────────────────────────────────────── */}
      {noData && (
        <div className="text-center py-6 text-zinc-600 text-[11px]">
          Engine activates when a trade signal is evaluated by the bot
        </div>
      )}
    </div>
  );
}
