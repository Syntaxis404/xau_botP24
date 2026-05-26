import { useState } from "react";
import { useShallow } from "zustand/react/shallow";
import { useBotStore } from "@/store/botStore";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid,
  Tooltip, ResponsiveContainer, ReferenceLine,
} from "recharts";
import {
  BarChart2, Play, Download, Trophy, Filter,
  TrendingUp, TrendingDown, Loader2, AlertCircle,
  CheckCircle2, Clock, ChevronUp, ChevronDown, Minus,
} from "lucide-react";
import type { ProBacktestStrategyResult } from "@/types/bot";

// ── Helpers ────────────────────────────────────────────────────────────────────

const usd   = (v: number) => `$${v.toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const pct   = (v: number) => `${v.toFixed(1)}%`;
const num   = (v: number, d = 2) => v.toFixed(d);
const clsPnl = (v: number) => v >= 0 ? "text-emerald-400" : "text-red-400";
const clsDelta = (v: number) => v > 0 ? "text-emerald-400" : v < 0 ? "text-red-400" : "text-muted-foreground";
const DeltaIcon = ({ v }: { v: number }) =>
  v > 0 ? <ChevronUp className="w-3 h-3 text-emerald-400 inline" />
        : v < 0 ? <ChevronDown className="w-3 h-3 text-red-400 inline" />
        : <Minus className="w-3 h-3 text-muted-foreground inline" />;

const STRATEGY_COLORS: Record<string, string> = {
  EMA_TREND: "#3b82f6",
  RSI:       "#f59e0b",
  BREAKOUT:  "#8b5cf6",
  COMBINED:  "#10b981",
};

const INTERVAL_OPTIONS = ["1h", "4h", "1day", "15min"];
const PERIOD_OPTIONS   = ["1mo", "3mo", "6mo", "1y", "2y"];

// ── Metric card ────────────────────────────────────────────────────────────────

function MetricCard({ label, value, sub, positive }: {
  label: string; value: string; sub?: string; positive?: boolean;
}) {
  const colorClass = positive === undefined ? "" : positive ? "text-emerald-400" : "text-red-400";
  return (
    <div className="bg-card/40 border border-border/30 rounded-lg p-3 space-y-0.5">
      <div className="text-[10px] uppercase tracking-widest text-muted-foreground">{label}</div>
      <div className={`text-lg font-bold font-mono ${colorClass}`}>{value}</div>
      {sub && <div className="text-[10px] text-muted-foreground">{sub}</div>}
    </div>
  );
}

// ── Equity curve chart ─────────────────────────────────────────────────────────

function EquityCurve({ data, color }: { data: { t: string; equity: number }[]; color: string }) {
  if (!data || data.length === 0) {
    return <div className="flex items-center justify-center h-32 text-xs text-muted-foreground">No equity data</div>;
  }
  const positive = data[data.length - 1]?.equity >= 0;
  return (
    <ResponsiveContainer width="100%" height={140}>
      <LineChart data={data} margin={{ top: 4, right: 4, left: 4, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.04)" />
        <XAxis dataKey="t" tick={{ fontSize: 9, fill: "#666" }} tickLine={false} axisLine={false}
          interval={Math.max(1, Math.floor(data.length / 6))} />
        <YAxis tick={{ fontSize: 9, fill: "#666" }} tickLine={false} axisLine={false}
          tickFormatter={v => `$${v.toFixed(0)}`} width={48} />
        <Tooltip
          contentStyle={{ background: "#0f172a", border: "1px solid rgba(255,255,255,0.08)", borderRadius: 6, fontSize: 11 }}
          formatter={(v: number) => [usd(v), "Equity"]}
          labelFormatter={l => `Date: ${l}`}
        />
        <ReferenceLine y={0} stroke="rgba(255,255,255,0.15)" strokeDasharray="4 4" />
        <Line type="monotone" dataKey="equity" stroke={color} strokeWidth={1.5}
          dot={false} activeDot={{ r: 3 }} />
      </LineChart>
    </ResponsiveContainer>
  );
}

// ── Strategy card ──────────────────────────────────────────────────────────────

function StrategyCard({ s, isBest }: { s: ProBacktestStrategyResult; isBest: boolean }) {
  const color = STRATEGY_COLORS[s.key] ?? "#6b7280";
  return (
    <Card className={`border-border/40 bg-card/40 shadow-none ${isBest ? "ring-1 ring-emerald-500/40" : ""}`}>
      <CardHeader className="pb-2">
        <CardTitle className="flex items-center justify-between text-sm">
          <div className="flex items-center gap-2">
            <span className="w-2.5 h-2.5 rounded-full" style={{ background: color }} />
            <span>{s.label}</span>
            {isBest && (
              <Badge variant="outline" className="text-[9px] text-emerald-400 border-emerald-500/30 bg-emerald-500/10 px-1 py-0">
                <Trophy className="w-2.5 h-2.5 mr-0.5" /> Best
              </Badge>
            )}
          </div>
          <Badge variant="outline" className={`text-[10px] px-1.5 py-0 ${s.net_pnl >= 0 ? "text-emerald-400 border-emerald-500/30 bg-emerald-500/10" : "text-red-400 border-red-500/30 bg-red-500/10"}`}>
            {s.net_pnl >= 0 ? "+" : ""}{usd(s.net_pnl)}
          </Badge>
        </CardTitle>
        <p className="text-[10px] text-muted-foreground">{s.description}</p>
      </CardHeader>
      <CardContent className="space-y-3">
        {/* Metrics grid */}
        <div className="grid grid-cols-3 gap-2">
          <MetricCard label="Win Rate"     value={pct(s.win_rate)}     positive={s.win_rate >= 50} />
          <MetricCard label="Profit Factor" value={num(s.profit_factor)} positive={s.profit_factor >= 1} />
          <MetricCard label="Avg R:R"       value={`1:${num(s.avg_rr)}`} />
          <MetricCard label="Total Trades"  value={String(s.total_trades)} sub={`${s.wins}W / ${s.losses}L`} />
          <MetricCard label="Max Drawdown"  value={usd(s.max_drawdown_usd)} positive={false} sub={`${pct(s.max_drawdown_pct)}`} />
          <MetricCard label="Sharpe"        value={num(s.sharpe_ratio)} positive={s.sharpe_ratio >= 1} />
        </div>

        {/* Equity curve */}
        <div>
          <div className="text-[10px] uppercase tracking-widest text-muted-foreground mb-1">Equity Curve</div>
          <EquityCurve data={s.equity_curve} color={color} />
        </div>

        {/* Session breakdown */}
        {Object.keys(s.by_session).length > 0 && (
          <div>
            <div className="text-[10px] uppercase tracking-widest text-muted-foreground mb-1.5">Session Performance</div>
            <div className="space-y-1">
              {Object.entries(s.by_session)
                .sort((a, b) => b[1].pnl - a[1].pnl)
                .map(([sess, d]) => (
                  <div key={sess} className="flex items-center justify-between text-xs border-b border-border/15 pb-1 last:border-0">
                    <span className="text-muted-foreground truncate max-w-[120px]">{sess}</span>
                    <div className="flex items-center gap-3">
                      <span className="text-muted-foreground">{d.trades} trades</span>
                      <span className="text-muted-foreground">{pct(d.win_rate)} WR</span>
                      <span className={`font-mono ${clsPnl(d.pnl)}`}>{d.pnl >= 0 ? "+" : ""}{usd(d.pnl)}</span>
                    </div>
                  </div>
                ))}
            </div>
          </div>
        )}

        {/* Direction breakdown */}
        {Object.keys(s.by_direction).length > 0 && (
          <div className="flex gap-3">
            {Object.entries(s.by_direction).map(([dir, d]) => (
              <div key={dir} className={`flex-1 rounded p-2 text-xs border ${dir === "BUY" ? "border-emerald-500/20 bg-emerald-500/5" : "border-red-500/20 bg-red-500/5"}`}>
                <div className="flex justify-between mb-0.5">
                  <span className={dir === "BUY" ? "text-emerald-400 font-medium" : "text-red-400 font-medium"}>{dir}</span>
                  <span className="text-muted-foreground">{d.trades} trades</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-muted-foreground">{pct(d.win_rate)} WR</span>
                  <span className={`font-mono ${clsPnl(d.pnl)}`}>{d.pnl >= 0 ? "+" : ""}{usd(d.pnl)}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

// ── Rankings table ─────────────────────────────────────────────────────────────

function RankingsTable({ rankings }: { rankings: ReturnType<typeof useBotStore.getState>["proBacktest"] extends null ? [] : NonNullable<ReturnType<typeof useBotStore.getState>["proBacktest"]>["rankings"] }) {
  return (
    <Card className="border-border/40 bg-card/40 shadow-none">
      <CardHeader className="pb-2">
        <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-2">
          <Trophy className="w-3.5 h-3.5" /> Setup Rankings
        </CardTitle>
      </CardHeader>
      <CardContent>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-[10px] text-muted-foreground uppercase tracking-wider border-b border-border/20">
                <th className="text-left pb-2 pr-3">#</th>
                <th className="text-left pb-2 pr-3">Strategy</th>
                <th className="text-right pb-2 pr-3">Profit Factor</th>
                <th className="text-right pb-2 pr-3">Win Rate</th>
                <th className="text-right pb-2 pr-3">Net P&L</th>
                <th className="text-right pb-2 pr-3">Trades</th>
                <th className="text-right pb-2 pr-3">Max DD</th>
                <th className="text-right pb-2">Sharpe</th>
              </tr>
            </thead>
            <tbody>
              {rankings.map((r) => (
                <tr key={r.rank} className="border-b border-border/10 last:border-0">
                  <td className="py-2 pr-3">
                    {r.rank === 1 ? <span className="text-yellow-400">🥇</span>
                      : r.rank === 2 ? <span className="text-gray-300">🥈</span>
                      : r.rank === 3 ? <span className="text-amber-600">🥉</span>
                      : <span className="text-muted-foreground">{r.rank}</span>}
                  </td>
                  <td className="py-2 pr-3">
                    <span className="flex items-center gap-1.5">
                      <span className="w-2 h-2 rounded-full" style={{ background: STRATEGY_COLORS[r.key] ?? "#6b7280" }} />
                      {r.label}
                    </span>
                  </td>
                  <td className={`py-2 pr-3 text-right font-mono ${r.profit_factor >= 1.5 ? "text-emerald-400" : r.profit_factor >= 1 ? "text-amber-400" : "text-red-400"}`}>
                    {num(r.profit_factor)}
                  </td>
                  <td className={`py-2 pr-3 text-right font-mono ${r.win_rate >= 55 ? "text-emerald-400" : r.win_rate >= 45 ? "text-amber-400" : "text-red-400"}`}>
                    {pct(r.win_rate)}
                  </td>
                  <td className={`py-2 pr-3 text-right font-mono ${clsPnl(r.net_pnl)}`}>
                    {r.net_pnl >= 0 ? "+" : ""}{usd(r.net_pnl)}
                  </td>
                  <td className="py-2 pr-3 text-right text-muted-foreground">{r.total_trades}</td>
                  <td className="py-2 pr-3 text-right font-mono text-red-400/80">{usd(r.max_drawdown_usd)}</td>
                  <td className={`py-2 text-right font-mono ${r.sharpe_ratio >= 1 ? "text-emerald-400" : "text-muted-foreground"}`}>
                    {num(r.sharpe_ratio)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </CardContent>
    </Card>
  );
}

// ── Filter analysis table ──────────────────────────────────────────────────────

function FilterAnalysis({ filters }: { filters: NonNullable<ReturnType<typeof useBotStore.getState>["proBacktest"]>["filter_analysis"] }) {
  return (
    <Card className="border-border/40 bg-card/40 shadow-none">
      <CardHeader className="pb-2">
        <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-2">
          <Filter className="w-3.5 h-3.5" /> Filter Impact Analysis
        </CardTitle>
        <p className="text-[10px] text-muted-foreground">
          How each filter affects the Combined strategy. Deltas are vs the baseline (EMA + RSI + Session).
        </p>
      </CardHeader>
      <CardContent>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-[10px] text-muted-foreground uppercase tracking-wider border-b border-border/20">
                <th className="text-left pb-2 pr-3">Configuration</th>
                <th className="text-right pb-2 pr-3">Trades</th>
                <th className="text-right pb-2 pr-3">Win Rate</th>
                <th className="text-right pb-2 pr-3">Δ WR</th>
                <th className="text-right pb-2 pr-3">Net P&L</th>
                <th className="text-right pb-2 pr-3">Δ P&L</th>
                <th className="text-right pb-2 pr-3">Profit Factor</th>
                <th className="text-right pb-2">Δ PF</th>
              </tr>
            </thead>
            <tbody>
              {filters.map((f) => (
                <tr key={f.key} className={`border-b border-border/10 last:border-0 ${f.key === "COMBINED" ? "bg-white/2" : ""}`}>
                  <td className="py-2 pr-3">
                    <div className="font-medium">{f.filter_name}</div>
                    <div className="text-[10px] text-muted-foreground">{f.description}</div>
                  </td>
                  <td className="py-2 pr-3 text-right text-muted-foreground">{f.total_trades}</td>
                  <td className={`py-2 pr-3 text-right font-mono ${f.win_rate >= 55 ? "text-emerald-400" : f.win_rate >= 45 ? "text-amber-400" : "text-red-400"}`}>
                    {pct(f.win_rate)}
                  </td>
                  <td className={`py-2 pr-3 text-right font-mono ${clsDelta(f.delta_win_rate)}`}>
                    {f.key === "COMBINED" ? "—" : <><DeltaIcon v={f.delta_win_rate} />{f.delta_win_rate > 0 ? "+" : ""}{num(f.delta_win_rate, 1)}%</>}
                  </td>
                  <td className={`py-2 pr-3 text-right font-mono ${clsPnl(f.net_pnl)}`}>
                    {f.net_pnl >= 0 ? "+" : ""}{usd(f.net_pnl)}
                  </td>
                  <td className={`py-2 pr-3 text-right font-mono ${clsDelta(f.delta_pnl)}`}>
                    {f.key === "COMBINED" ? "—" : <><DeltaIcon v={f.delta_pnl} />{f.delta_pnl > 0 ? "+" : ""}{usd(f.delta_pnl)}</>}
                  </td>
                  <td className={`py-2 pr-3 text-right font-mono ${f.profit_factor >= 1.5 ? "text-emerald-400" : f.profit_factor >= 1 ? "text-amber-400" : "text-red-400"}`}>
                    {num(f.profit_factor)}
                  </td>
                  <td className={`py-2 text-right font-mono ${clsDelta(f.delta_profit_factor)}`}>
                    {f.key === "COMBINED" ? "—" : <><DeltaIcon v={f.delta_profit_factor} />{f.delta_profit_factor > 0 ? "+" : ""}{num(f.delta_profit_factor)}</>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </CardContent>
    </Card>
  );
}

// ── Main component ─────────────────────────────────────────────────────────────

export default function ProBacktestPanel() {
  const { proBacktest, runProBacktest } = useBotStore(
    useShallow(s => ({ proBacktest: s.proBacktest, runProBacktest: s.runProBacktest }))
  );

  const [interval, setInterval] = useState("1h");
  const [period,   setPeriod]   = useState("6mo");
  const [activeTab, setActiveTab] = useState("strategies");

  const isRunning = proBacktest?.status === "running";
  const isComplete = proBacktest?.status === "complete";
  const isError   = proBacktest?.status === "error";
  const isIdle    = !proBacktest || proBacktest.status === "idle";

  const handleRun = () => runProBacktest({ interval, period });

  const handleDownload = () => {
    window.open("/api/backtest-pro/csv", "_blank");
  };

  return (
    <div className="space-y-4">
      {/* Header controls */}
      <Card className="border-border/40 bg-card/40 shadow-none">
        <CardHeader className="pb-3">
          <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest flex items-center gap-2">
            <BarChart2 className="w-3.5 h-3.5" /> Professional Backtester — XAUUSD
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-end gap-3">
            {/* Interval */}
            <div className="space-y-1">
              <label className="text-[10px] uppercase tracking-widest text-muted-foreground">Candle</label>
              <div className="flex gap-1">
                {INTERVAL_OPTIONS.map(i => (
                  <button key={i} onClick={() => setInterval(i)}
                    className={`px-2 py-1 rounded text-[11px] font-mono border transition-colors ${
                      interval === i
                        ? "bg-primary/20 border-primary/40 text-primary"
                        : "bg-card/40 border-border/30 text-muted-foreground hover:text-foreground"
                    }`}>
                    {i}
                  </button>
                ))}
              </div>
            </div>

            {/* Period */}
            <div className="space-y-1">
              <label className="text-[10px] uppercase tracking-widest text-muted-foreground">Period</label>
              <div className="flex gap-1">
                {PERIOD_OPTIONS.map(p => (
                  <button key={p} onClick={() => setPeriod(p)}
                    className={`px-2 py-1 rounded text-[11px] font-mono border transition-colors ${
                      period === p
                        ? "bg-primary/20 border-primary/40 text-primary"
                        : "bg-card/40 border-border/30 text-muted-foreground hover:text-foreground"
                    }`}>
                    {p}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex gap-2 ml-auto">
              {isComplete && (
                <Button size="sm" variant="outline" onClick={handleDownload} className="text-xs h-8">
                  <Download className="w-3 h-3 mr-1" /> CSV
                </Button>
              )}
              <Button size="sm" onClick={handleRun} disabled={isRunning} className="text-xs h-8">
                {isRunning
                  ? <><Loader2 className="w-3 h-3 mr-1 animate-spin" /> Running…</>
                  : <><Play className="w-3 h-3 mr-1" /> Run Backtest</>}
              </Button>
            </div>
          </div>

          {/* Status line */}
          <div className="mt-3 flex items-center gap-2 text-xs">
            {isRunning && (
              <Badge variant="outline" className="text-amber-400 border-amber-500/30 bg-amber-500/10 text-[10px]">
                <Loader2 className="w-2.5 h-2.5 mr-1 animate-spin" /> Running — testing 4 strategies + filter analysis…
              </Badge>
            )}
            {isComplete && (
              <Badge variant="outline" className="text-emerald-400 border-emerald-500/30 bg-emerald-500/10 text-[10px]">
                <CheckCircle2 className="w-2.5 h-2.5 mr-1" />
                Complete — {proBacktest.data_candles} candles ({proBacktest.data_from} → {proBacktest.data_to})
              </Badge>
            )}
            {isError && (
              <Badge variant="outline" className="text-red-400 border-red-500/30 bg-red-500/10 text-[10px]">
                <AlertCircle className="w-2.5 h-2.5 mr-1" /> Error: {proBacktest.error}
              </Badge>
            )}
            {isIdle && (
              <span className="text-muted-foreground text-[11px] flex items-center gap-1">
                <Clock className="w-3 h-3" /> No results yet — configure and run a backtest above.
              </span>
            )}
            {isComplete && (
              <span className="text-muted-foreground text-[11px] ml-2">
                Best: <span className="text-emerald-400">{proBacktest.best_strategy}</span> · Best session: <span className="text-emerald-400">{proBacktest.best_session}</span>
              </span>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Running skeleton */}
      {isRunning && (
        <div className="space-y-3">
          {[1,2,3,4].map(i => <Skeleton key={i} className="h-64 w-full rounded-lg" />)}
        </div>
      )}

      {/* Results */}
      {isComplete && proBacktest.strategies.length > 0 && (
        <Tabs value={activeTab} onValueChange={setActiveTab}>
          <TabsList className="h-8 text-[11px]">
            <TabsTrigger value="strategies" className="text-[11px]">
              <TrendingUp className="w-3 h-3 mr-1" /> Strategies
            </TabsTrigger>
            <TabsTrigger value="rankings" className="text-[11px]">
              <Trophy className="w-3 h-3 mr-1" /> Rankings
            </TabsTrigger>
            <TabsTrigger value="filters" className="text-[11px]">
              <Filter className="w-3 h-3 mr-1" /> Filter Analysis
            </TabsTrigger>
          </TabsList>

          {/* ── Strategies tab ──────────────────────────────────────────────── */}
          <TabsContent value="strategies" className="space-y-4 mt-3">
            {/* Summary row */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              {proBacktest.strategies.map(s => (
                <div key={s.key} className={`rounded-lg border p-3 text-center ${s.key === proBacktest.best_strategy ? "border-emerald-500/30 bg-emerald-500/5" : "border-border/30 bg-card/40"}`}>
                  <div className="flex items-center justify-center gap-1.5 mb-1">
                    <span className="w-2 h-2 rounded-full" style={{ background: STRATEGY_COLORS[s.key] ?? "#6b7280" }} />
                    <span className="text-[10px] font-medium">{s.label}</span>
                    {s.key === proBacktest.best_strategy && <Trophy className="w-3 h-3 text-yellow-400" />}
                  </div>
                  <div className={`text-base font-bold font-mono ${clsPnl(s.net_pnl)}`}>
                    {s.net_pnl >= 0 ? "+" : ""}{usd(s.net_pnl)}
                  </div>
                  <div className="text-[10px] text-muted-foreground">{pct(s.win_rate)} WR · PF {num(s.profit_factor)}</div>
                </div>
              ))}
            </div>

            {/* Full strategy cards */}
            {proBacktest.strategies.map(s => (
              <StrategyCard key={s.key} s={s} isBest={s.key === proBacktest.best_strategy} />
            ))}
          </TabsContent>

          {/* ── Rankings tab ────────────────────────────────────────────────── */}
          <TabsContent value="rankings" className="mt-3">
            <RankingsTable rankings={proBacktest.rankings} />

            {/* Best setup callout */}
            {proBacktest.rankings.length > 0 && (
              <Card className="border-emerald-500/20 bg-emerald-500/5 shadow-none mt-4">
                <CardContent className="pt-4 pb-3">
                  <div className="flex items-center gap-2 text-sm">
                    <Trophy className="w-4 h-4 text-yellow-400" />
                    <span className="font-medium text-emerald-400">{proBacktest.rankings[0]?.label}</span>
                    <span className="text-muted-foreground text-xs">is the most profitable setup with PF {num(proBacktest.rankings[0]?.profit_factor ?? 0)} and {pct(proBacktest.rankings[0]?.win_rate ?? 0)} win rate.</span>
                  </div>
                  {proBacktest.rankings.length > 1 && (
                    <div className="mt-1 text-xs text-muted-foreground ml-6">
                      Runner-up: <span className="text-amber-400">{proBacktest.rankings[1]?.label}</span> (PF {num(proBacktest.rankings[1]?.profit_factor ?? 0)})
                    </div>
                  )}
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* ── Filter analysis tab ──────────────────────────────────────────── */}
          <TabsContent value="filters" className="mt-3 space-y-4">
            <FilterAnalysis filters={proBacktest.filter_analysis} />

            {/* Insights */}
            {proBacktest.filter_analysis.length > 0 && (() => {
              const base   = proBacktest.filter_analysis.find(f => f.key === "COMBINED");
              const better = proBacktest.filter_analysis.filter(f => f.key !== "COMBINED" && f.delta_profit_factor > 0)
                               .sort((a, b) => b.delta_profit_factor - a.delta_profit_factor);
              const worse  = proBacktest.filter_analysis.filter(f => f.key !== "COMBINED" && f.delta_profit_factor < 0)
                               .sort((a, b) => a.delta_profit_factor - b.delta_profit_factor);
              return (
                <Card className="border-border/40 bg-card/40 shadow-none">
                  <CardHeader className="pb-2">
                    <CardTitle className="text-xs text-muted-foreground uppercase tracking-widest">Insights</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2 text-xs">
                    {base && (
                      <div className="text-muted-foreground">
                        Baseline (Combined): <span className="text-foreground">{pct(base.win_rate)} WR</span>, PF <span className="text-foreground">{num(base.profit_factor)}</span>, P&L <span className={clsPnl(base.net_pnl)}>{usd(base.net_pnl)}</span>
                      </div>
                    )}
                    {better.length > 0 && (
                      <div className="flex items-start gap-1.5">
                        <TrendingUp className="w-3.5 h-3.5 text-emerald-400 mt-0.5 shrink-0" />
                        <span className="text-emerald-400">
                          Filters that improve precision: {better.map(f => f.filter_name).join(", ")}.
                        </span>
                      </div>
                    )}
                    {worse.length > 0 && (
                      <div className="flex items-start gap-1.5">
                        <TrendingDown className="w-3.5 h-3.5 text-red-400 mt-0.5 shrink-0" />
                        <span className="text-red-400/80">
                          Configurations that reduce performance: {worse.map(f => f.filter_name).join(", ")}.
                        </span>
                      </div>
                    )}
                  </CardContent>
                </Card>
              );
            })()}
          </TabsContent>
        </Tabs>
      )}

      {/* Error state */}
      {isError && (
        <Card className="border-red-500/20 bg-red-500/5 shadow-none">
          <CardContent className="pt-4 pb-3 flex items-center gap-2 text-sm">
            <AlertCircle className="w-4 h-4 text-red-400 shrink-0" />
            <div>
              <div className="text-red-400 font-medium">Backtest failed</div>
              <div className="text-xs text-muted-foreground mt-0.5">{proBacktest?.error}</div>
              <div className="text-xs text-muted-foreground mt-1">
                Make sure TWELVEDATA_API_KEY or ALPHAVANTAGE_API_KEY is set in Secrets, or that cached data exists.
              </div>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
