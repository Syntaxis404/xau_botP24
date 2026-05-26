// ─────────────────────────────────────────────────────────────────────────────
// MasterStatusBar — fixed global status banner.
//
// Derives a single MasterState from the Zustand store and displays it with
// animated icon, color, time-since-change, and last cycle info.
// ─────────────────────────────────────────────────────────────────────────────

import { useMemo, useEffect, useState, memo } from "react";
import { useShallow } from "zustand/react/shallow";
import { useBotStore } from "@/store/botStore";
import {
  Activity, AlertTriangle, Circle, Pause, TrendingUp,
  TrendingDown, Lock, Moon, RefreshCcw, WifiOff, Clock,
} from "lucide-react";
import { formatDistanceToNowStrict } from "date-fns";

// ── Master state type ─────────────────────────────────────────────────────────

type MasterState =
  | "analyzing"
  | "waiting"
  | "entering"
  | "managing"
  | "closed"
  | "paused"
  | "recovery"
  | "stopped"
  | "offline";

interface StateConfig {
  label:       string;
  emoji:       string;
  bg:          string;
  text:        string;
  border:      string;
  dot:         string;
  pulse:       boolean;
  Icon:        React.ComponentType<{ className?: string }>;
}

const STATE_CFG: Record<MasterState, StateConfig> = {
  analyzing: {
    label: "ANALYZING MARKET",
    emoji: "🟢", bg: "bg-emerald-500/10", text: "text-emerald-400", border: "border-emerald-500/25",
    dot: "bg-emerald-400", pulse: true, Icon: Activity,
  },
  waiting: {
    label: "WAITING FOR SIGNAL",
    emoji: "🟡", bg: "bg-amber-500/10", text: "text-amber-400", border: "border-amber-500/25",
    dot: "bg-amber-400", pulse: true, Icon: Clock,
  },
  entering: {
    label: "ENTERING TRADE",
    emoji: "🔵", bg: "bg-blue-500/10", text: "text-blue-400", border: "border-blue-500/25",
    dot: "bg-blue-400", pulse: true, Icon: TrendingUp,
  },
  managing: {
    label: "MANAGING POSITION",
    emoji: "🟣", bg: "bg-purple-500/10", text: "text-purple-400", border: "border-purple-500/25",
    dot: "bg-purple-400", pulse: true, Icon: TrendingDown,
  },
  closed: {
    label: "MARKET CLOSED",
    emoji: "🔴", bg: "bg-red-500/8", text: "text-red-400", border: "border-red-500/20",
    dot: "bg-red-400", pulse: false, Icon: Moon,
  },
  paused: {
    label: "PAUSED",
    emoji: "⚪", bg: "bg-gray-500/10", text: "text-gray-400", border: "border-gray-500/20",
    dot: "bg-gray-400", pulse: false, Icon: Pause,
  },
  recovery: {
    label: "ERROR RECOVERY",
    emoji: "⚠️", bg: "bg-orange-500/10", text: "text-orange-400", border: "border-orange-500/25",
    dot: "bg-orange-400", pulse: true, Icon: AlertTriangle,
  },
  stopped: {
    label: "BOT STOPPED",
    emoji: "⚫", bg: "bg-gray-700/20", text: "text-gray-500", border: "border-gray-600/20",
    dot: "bg-gray-600", pulse: false, Icon: Lock,
  },
  offline: {
    label: "API OFFLINE",
    emoji: "💀", bg: "bg-red-900/15", text: "text-red-500", border: "border-red-600/25",
    dot: "bg-red-500", pulse: true, Icon: WifiOff,
  },
};

// ── Derive master state from store slices ─────────────────────────────────────

function deriveMasterState(
  runtime:     ReturnType<typeof useBotStore.getState>["runtime"],
  risk:        ReturnType<typeof useBotStore.getState>["risk"],
  trades:      ReturnType<typeof useBotStore.getState>["trades"],
  controlData: ReturnType<typeof useBotStore.getState>["controlData"],
  cooldown:    ReturnType<typeof useBotStore.getState>["cooldown"],
  isOffline:   boolean,
): MasterState {
  if (isOffline && !runtime) return "offline";

  const cmd = controlData?.command;
  if (cmd === "stop" || cmd === "emergency_stop") return "stopped";
  if (cmd === "paused") return "paused";

  if (!runtime) return "stopped";

  const health = runtime.health;
  if (health === "stopped") return "stopped";
  if (health === "crashed" || health === "critical") return "recovery";
  if (health === "recovering") return "recovery";
  if (health === "paused") return "paused";
  if (health === "starting") return "stopped";

  // Active trade?
  if (trades && trades.open_trades.length > 0) return "managing";

  // Risk / session blocked?
  if (risk) {
    if (risk.session_blocked) return "closed";
    if (risk.is_rollover)     return "closed";
    if (risk.safe_mode || risk.blocked) return "waiting";
  }

  if (cooldown?.active) return "waiting";

  return "analyzing";
}

// ── Time since helper ─────────────────────────────────────────────────────────

function useElapsed(from: Date | null): string {
  const [label, setLabel] = useState("");

  useEffect(() => {
    if (!from) { setLabel(""); return; }
    const tick = () => {
      try { setLabel(formatDistanceToNowStrict(from, { addSuffix: false })); }
      catch { setLabel(""); }
    };
    tick();
    const id = setInterval(tick, 5_000);
    return () => clearInterval(id);
  }, [from]);

  return label;
}

// ── Component ─────────────────────────────────────────────────────────────────

function MasterStatusBar() {
  const { runtime, risk, trades, controlData, cooldown, lastRefreshed, isOffline } =
    useBotStore(useShallow(s => ({
      runtime:     s.runtime,
      risk:        s.risk,
      trades:      s.trades,
      controlData: s.controlData,
      cooldown:    s.cooldown,
      lastRefreshed: s.lastRefreshed,
      isOffline:   s.isOffline,
    })));

  const masterState = useMemo(
    () => deriveMasterState(runtime, risk, trades, controlData, cooldown, isOffline),
    [runtime, risk, trades, controlData, cooldown, isOffline],
  );

  const cfg = STATE_CFG[masterState];
  const elapsed = useElapsed(lastRefreshed);

  const lastCycleAt = runtime?.last_cycle_at
    ? new Date(runtime.last_cycle_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })
    : "--:--:--";

  const openTrades = trades?.open_trades.length ?? 0;
  const Icon = cfg.Icon;

  return (
    <div className={`sticky top-0 z-50 border-b ${cfg.border} ${cfg.bg} backdrop-blur-md`}>
      <div className="container mx-auto px-4 h-14 flex items-center justify-between gap-4">

        {/* Left: brand + state */}
        <div className="flex items-center gap-3 min-w-0">
          <span className={`text-base font-bold tracking-tight text-white shrink-0`}>
            XAUUSD Bot
          </span>

          <div className={`flex items-center gap-2 px-3 py-1 rounded-full border ${cfg.border} ${cfg.bg}`}>
            {/* Animated dot */}
            <span className="relative flex h-2.5 w-2.5 shrink-0">
              <span className={`${cfg.pulse ? "animate-ping" : ""} absolute inline-flex h-full w-full rounded-full ${cfg.dot} opacity-60`} />
              <span className={`relative inline-flex rounded-full h-2.5 w-2.5 ${cfg.dot}`} />
            </span>

            {/* Icon */}
            <Icon className={`w-3.5 h-3.5 ${cfg.text} shrink-0`} />

            {/* Label */}
            <span className={`text-xs font-bold tracking-widest uppercase ${cfg.text} hidden sm:inline`}>
              {cfg.label}
            </span>
            <span className={`text-xs font-bold tracking-widest uppercase ${cfg.text} sm:hidden`}>
              {cfg.emoji}
            </span>
          </div>
        </div>

        {/* Right: stats row */}
        <div className="flex items-center gap-4 text-[11px] text-muted-foreground shrink-0">

          {/* Open trades */}
          <div className={`items-center gap-1 ${openTrades > 0 ? "flex" : "hidden"}`}>
            <span className="text-purple-400 font-bold">{openTrades}</span>
            <span className="hidden md:inline">open trade{openTrades > 1 ? "s" : ""}</span>
          </div>

          {/* Last cycle */}
          <div className="hidden md:flex items-center gap-1">
            <RefreshCcw className="w-3 h-3" />
            <span>Cycle {lastCycleAt}</span>
          </div>

          {/* Uptime */}
          <div className={`items-center gap-1 ${runtime?.uptime ? "hidden lg:flex" : "hidden"}`}>
            <Clock className="w-3 h-3" />
            <span>{runtime?.uptime}</span>
          </div>

          {/* Elapsed since last refresh */}
          <div className={`items-center gap-1 ${elapsed ? "flex" : "hidden"}`}>
            <Circle className="w-2 h-2 fill-current text-emerald-500" />
            <span className="hidden sm:inline">{elapsed} ago</span>
          </div>
        </div>
      </div>
    </div>
  );
}

export default memo(MasterStatusBar);
