"""
supervisor.py
─────────────
Outer process supervisor for the XAUUSD trading bot watchdog.

This is the Replit workflow entry point:
    cd python-app && python supervisor.py

What it does
────────────
1. Enforces single-instance via PID lock file (trades/supervisor.pid)
2. Spawns watchdog.py as a managed child subprocess
3. On crash / unexpected exit → auto-restarts with exponential backoff
4. Reads trades/supervisor_command.json every 5 s for Telegram commands:
      start_bot   → start watchdog if not already running
      stop_bot    → stop watchdog cleanly, suppress auto-restart
      restart_bot → kill + restart watchdog
5. Sends Telegram alerts on startup / restart / crash
6. Writes supervisor status to trades/supervisor_state.json
7. Handles SIGTERM / SIGINT for graceful shutdown
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone

# ── Paths (stdlib only — no project imports at module level) ──────────────────

_BOT_DIR    = os.path.dirname(os.path.abspath(__file__))
_TRADES_DIR = os.path.join(_BOT_DIR, "trades")
_LOGS_DIR   = os.path.join(_BOT_DIR, "logs")

os.makedirs(_TRADES_DIR, exist_ok=True)
os.makedirs(_LOGS_DIR,   exist_ok=True)

_PID_FILE        = os.path.join(_TRADES_DIR, "supervisor.pid")
_SUPERVISOR_CMD  = os.path.join(_TRADES_DIR, "supervisor_command.json")
_SUPERVISOR_STATE= os.path.join(_TRADES_DIR, "supervisor_state.json")
_RUNTIME_STATE   = os.path.join(_TRADES_DIR, "runtime_state.json")

# ── Tuning ────────────────────────────────────────────────────────────────────

_POLL_INTERVAL   = 5      # seconds between supervisor checks
_BACKOFF_STEPS   = [5, 10, 30, 60, 120, 300]   # restart delay sequence (s)
_MAX_CRASHES     = int(os.getenv("SUPERVISOR_MAX_CRASHES", "0"))  # 0 = unlimited
_HEARTBEAT_LOG   = 300    # seconds between supervisor heartbeat log lines

# ── Global state ──────────────────────────────────────────────────────────────

_shutdown         = False
_manually_stopped = False
_proc: subprocess.Popen | None = None
_crash_count      = 0
_start_time       = time.time()


# ─────────────────────────────────────────────────────────────────────────────
# Utilities
# ─────────────────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _write_state(status: str, detail: str = "") -> None:
    tmp = _SUPERVISOR_STATE + ".tmp"
    try:
        with open(tmp, "w") as fh:
            json.dump({
                "status":       status,
                "detail":       detail,
                "crash_count":  _crash_count,
                "pid":          os.getpid(),
                "child_pid":    _proc.pid if _proc and _proc.poll() is None else None,
                "updated_at":   _now(),
            }, fh, indent=2)
        os.replace(tmp, _SUPERVISOR_STATE)
    except Exception:
        pass


def _write_pid() -> None:
    try:
        with open(_PID_FILE, "w") as fh:
            fh.write(str(os.getpid()))
    except Exception:
        pass


def _remove_pid() -> None:
    try:
        os.remove(_PID_FILE)
    except Exception:
        pass


def _check_existing_instance() -> bool:
    """Return True if another supervisor is already running."""
    if not os.path.isfile(_PID_FILE):
        return False
    try:
        with open(_PID_FILE) as fh:
            pid = int(fh.read().strip())
        if pid == os.getpid():
            return False
        # Check if that PID is actually alive
        os.kill(pid, 0)
        return True   # process exists
    except (ProcessLookupError, PermissionError):
        return False   # stale PID — process is gone
    except Exception:
        return False


# ─────────────────────────────────────────────────────────────────────────────
# Telegram helpers (stdlib requests only to keep startup clean)
# ─────────────────────────────────────────────────────────────────────────────

def _get_telegram_creds() -> tuple[str, str]:
    """Read TOKEN + CHAT_ID from env or trades/saved_config.json."""
    token   = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        try:
            cfg_path = os.path.join(_TRADES_DIR, "saved_config.json")
            with open(cfg_path) as fh:
                cfg = json.load(fh)
            token   = token   or cfg.get("TELEGRAM_BOT_TOKEN", "")
            chat_id = chat_id or cfg.get("TELEGRAM_CHAT_ID", "")
        except Exception:
            pass
    return token, chat_id


def _tg_send(text: str) -> None:
    """Best-effort Telegram message — never raises."""
    try:
        import requests
        token, chat_id = _get_telegram_creds()
        if not token or not chat_id:
            return
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": text},
            timeout=10,
        )
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# Supervisor command file
# ─────────────────────────────────────────────────────────────────────────────

def _read_supervisor_cmd() -> str:
    """Return pending supervisor command or empty string."""
    try:
        with open(_SUPERVISOR_CMD) as fh:
            data = json.load(fh)
        return data.get("command", "")
    except Exception:
        return ""


def _clear_supervisor_cmd() -> None:
    tmp = _SUPERVISOR_CMD + ".tmp"
    try:
        with open(tmp, "w") as fh:
            json.dump({"command": "none", "cleared_at": _now()}, fh, indent=2)
        os.replace(tmp, _SUPERVISOR_CMD)
    except Exception:
        pass


def write_supervisor_command(command: str, source: str = "telegram") -> None:
    """Public helper — called by telegram_commands to request a supervisor action."""
    tmp = _SUPERVISOR_CMD + ".tmp"
    os.makedirs(_TRADES_DIR, exist_ok=True)
    with open(tmp, "w") as fh:
        json.dump({"command": command, "source": source, "requested_at": _now()}, fh, indent=2)
    os.replace(tmp, _SUPERVISOR_CMD)


# ─────────────────────────────────────────────────────────────────────────────
# Process management
# ─────────────────────────────────────────────────────────────────────────────

def _start_watchdog() -> subprocess.Popen:
    """Launch watchdog.py and return the Popen object."""
    global _proc
    script = os.path.join(_BOT_DIR, "watchdog.py")
    _proc = subprocess.Popen(
        [sys.executable, script],
        cwd=_BOT_DIR,
    )
    print(f"[SUPERVISOR] Watchdog started — PID {_proc.pid}")
    return _proc


def _stop_watchdog(reason: str = "supervisor") -> None:
    """Send SIGTERM to watchdog and wait up to 15 s."""
    global _proc
    if _proc is None or _proc.poll() is not None:
        return
    print(f"[SUPERVISOR] Stopping watchdog (reason={reason})…")
    try:
        _proc.terminate()
        try:
            _proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            print("[SUPERVISOR] Watchdog did not exit in 15 s — sending SIGKILL")
            _proc.kill()
            _proc.wait(timeout=5)
    except Exception as exc:
        print(f"[SUPERVISOR] Error stopping watchdog: {exc}")


# ─────────────────────────────────────────────────────────────────────────────
# Signal handling
# ─────────────────────────────────────────────────────────────────────────────

def _on_signal(signum, _frame):
    global _shutdown
    _shutdown = True
    print(f"[SUPERVISOR] Signal {signum} received — shutting down…")


signal.signal(signal.SIGTERM, _on_signal)
signal.signal(signal.SIGINT,  _on_signal)


# ─────────────────────────────────────────────────────────────────────────────
# Main supervisor loop
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    global _shutdown, _manually_stopped, _crash_count, _proc

    print(f"[SUPERVISOR] ═══════════════════════════════════")
    print(f"[SUPERVISOR] XAUUSD Bot Supervisor starting")
    print(f"[SUPERVISOR] PID: {os.getpid()}")
    print(f"[SUPERVISOR] Time: {_now()}")
    print(f"[SUPERVISOR] ═══════════════════════════════════")

    # ── Single-instance guard ─────────────────────────────────────────────────
    if _check_existing_instance():
        print("[SUPERVISOR] ❌ Another supervisor instance is already running.")
        print("[SUPERVISOR]    Check trades/supervisor.pid and kill the old process first.")
        sys.exit(1)

    _write_pid()
    _write_state("starting", "Supervisor initializing")

    _tg_send(
        f"🤖 XAUUSD BOT SUPERVISOR ONLINE\n"
        f"{'─'*30}\n"
        f"⏰ {_now()}\n"
        f"🔄 Auto-restart: {'unlimited' if _MAX_CRASHES == 0 else str(_MAX_CRASHES)}\n"
        f"📡 Telegram control: active\n\n"
        f"Iniciando watchdog…"
    )

    # ── First start ───────────────────────────────────────────────────────────
    _start_watchdog()
    _write_state("running", "Watchdog active")

    _last_hb_log   = time.time()
    _backoff_index = 0

    # ── Main loop ─────────────────────────────────────────────────────────────
    while not _shutdown:
        time.sleep(_POLL_INTERVAL)

        # ── Heartbeat log ─────────────────────────────────────────────────────
        if time.time() - _last_hb_log >= _HEARTBEAT_LOG:
            alive = _proc and _proc.poll() is None
            print(
                f"[SUPERVISOR] heartbeat  alive={alive}  "
                f"crashes={_crash_count}  "
                f"uptime={int(time.time()-_start_time)}s  "
                f"manually_stopped={_manually_stopped}"
            )
            _last_hb_log = time.time()

        # ── Check supervisor command ───────────────────────────────────────────
        cmd = _read_supervisor_cmd()
        if cmd and cmd != "none":
            print(f"[SUPERVISOR] Telegram command: {cmd}")
            _clear_supervisor_cmd()

            if cmd == "start_bot":
                if _manually_stopped or (_proc is None or _proc.poll() is not None):
                    _manually_stopped = False
                    _backoff_index = 0
                    _start_watchdog()
                    _write_state("running", "Watchdog started via Telegram /startbot")
                    _tg_send(
                        f"▶️ BOT INICIADO\n\n"
                        f"⏰ {_now()}\n"
                        f"✅ Watchdog activo — ciclos de trading en marcha."
                    )
                else:
                    _tg_send(f"ℹ️ El bot ya está ejecutándose.\n⏰ {_now()}")

            elif cmd == "stop_bot":
                _manually_stopped = True
                _stop_watchdog("telegram_stopbot")
                _write_state("stopped", "Stopped via Telegram /stopbot")
                _tg_send(
                    f"⏹ BOT DETENIDO\n\n"
                    f"⏰ {_now()}\n"
                    f"El supervisor NO lo reiniciará automáticamente.\n"
                    f"Usa /startbot para volver a arrancarlo."
                )

            elif cmd == "restart_bot":
                _manually_stopped = False
                _backoff_index = 0
                _stop_watchdog("telegram_restartbot")
                time.sleep(3)
                _start_watchdog()
                _write_state("running", "Watchdog restarted via Telegram /restartbot")
                _tg_send(
                    f"🔄 BOT REINICIADO\n\n"
                    f"⏰ {_now()}\n"
                    f"✅ Watchdog arrancado de nuevo — reanudando ciclos."
                )

        # ── Check if watchdog is still alive ──────────────────────────────────
        if _proc is None:
            continue

        exit_code = _proc.poll()
        if exit_code is None:
            # Still running — all good
            continue

        # Watchdog exited
        print(f"[SUPERVISOR] Watchdog exited with code {exit_code} at {_now()}")

        if _manually_stopped or _shutdown:
            print("[SUPERVISOR] Exit was requested — not restarting.")
            _write_state("stopped", f"Exit code {exit_code} (manual stop)")
            break

        # Unexpected exit → auto-restart
        _crash_count += 1
        print(f"[SUPERVISOR] Unexpected exit — crash #{_crash_count}")
        _write_state("crashed", f"Crash #{_crash_count}, exit code {exit_code}")

        if _MAX_CRASHES > 0 and _crash_count >= _MAX_CRASHES:
            print(f"[SUPERVISOR] Max crashes ({_MAX_CRASHES}) reached — giving up.")
            _tg_send(
                f"🆘 SUPERVISOR GIVING UP\n\n"
                f"⏰ {_now()}\n"
                f"💥 Crashes: {_crash_count}/{_MAX_CRASHES}\n"
                f"El supervisor ha parado de reiniciar.\n"
                f"Revisión manual necesaria."
            )
            break

        # Exponential backoff
        delay = _BACKOFF_STEPS[min(_backoff_index, len(_BACKOFF_STEPS)-1)]
        _backoff_index += 1
        print(f"[SUPERVISOR] Restarting in {delay}s… (crash #{_crash_count})")

        _tg_send(
            f"⚠️ WATCHDOG CRASHED — Reiniciando\n\n"
            f"⏰ {_now()}\n"
            f"💥 Crash #{_crash_count}  |  Exit code: {exit_code}\n"
            f"⏳ Reintentando en {delay}s…"
        )

        # Wait with shutdown check
        for _ in range(delay):
            if _shutdown:
                break
            # Check for start/stop commands during wait
            cmd2 = _read_supervisor_cmd()
            if cmd2 == "stop_bot":
                _manually_stopped = True
                _clear_supervisor_cmd()
                break
            time.sleep(1)

        if _shutdown or _manually_stopped:
            break

        _start_watchdog()
        _write_state("running", f"Restarted after crash #{_crash_count}")

        # Reset backoff on successful restart
        if _backoff_index > 2:
            # Only reset fully after 5 min uptime (checked in next iteration)
            pass

    # ── Cleanup ───────────────────────────────────────────────────────────────
    _stop_watchdog("supervisor_shutdown")
    _remove_pid()
    _write_state("stopped", "Supervisor shut down cleanly")
    print(f"[SUPERVISOR] Clean shutdown at {_now()}")

    _tg_send(
        f"🛑 SUPERVISOR STOPPED\n\n"
        f"⏰ {_now()}\n"
        f"El supervisor y el watchdog se detuvieron limpiamente.\n"
        f"Reinicia el Repl para volver a arrancar el bot."
    )


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as _top:
        _tb = traceback.format_exc()
        print(f"[SUPERVISOR] FATAL: {_top}\n{_tb}")
        _remove_pid()
        _tg_send(f"🆘 SUPERVISOR FATAL ERROR\n\n{_now()}\n{str(_top)[:300]}")
        sys.exit(1)
