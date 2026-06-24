"""Bot Manager — process monitoring and lifecycle control for trading bots."""

import asyncio
import logging
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import psutil
from fastapi import WebSocket, WebSocketDisconnect

from src.dashboard.backend.models.bot import BotInfo, BotStatus

logger = logging.getLogger(__name__)

# Project root: the directory containing the .bat files
PROJECT_ROOT = Path(__file__).resolve().parents[4]


@dataclass
class BotConfig:
    """Static configuration for a registered bot."""

    name: str
    bat_file: str
    state_file: str | None
    mode: str  # "paper" or "live"


@dataclass
class BotProcess:
    """Runtime state for a managed bot process."""

    pid: int | None = None
    start_time: float | None = None  # epoch seconds when process was started
    error_reason: str | None = None


BOT_REGISTRY: dict[str, BotConfig] = {
    "accumulator_swing": BotConfig(
        name="Accumulator Swing",
        bat_file="accumulator_run.bat",
        state_file="logs/accumulator_state.json",
        mode="paper",
    ),
    "bottom_detector_multi": BotConfig(
        name="Bottom Detector Multi",
        bat_file="bottom_detector_multi.bat",
        state_file="logs/bottom_detector_state_eth.json",
        mode="live",
    ),
    "bottom_detector_macro": BotConfig(
        name="Bottom Detector Macro",
        bat_file="bottom_detector_macro.bat",
        state_file="logs/macro_bottom_state_eth.json",
        mode="live",
    ),
    "rsi_divergence": BotConfig(
        name="RSI Divergence",
        bat_file="rsi_divergence_run.bat",
        state_file="logs/rsi_divergence_state.json",
        mode="paper",
    ),
    "alerts": BotConfig(
        name="Alerts",
        bat_file="alerts.bat",
        state_file=None,
        mode="live",
    ),
    "monitor_daemon": BotConfig(
        name="Monitor Daemon",
        bat_file="monitor_daemon.bat",
        state_file=None,
        mode="live",
    ),
}


class BotManager:
    """Monitors bot processes and handles start/stop lifecycle."""

    def __init__(self, project_root: Path | None = None) -> None:
        self._project_root = project_root or PROJECT_ROOT
        self._processes: dict[str, BotProcess] = {
            bot_id: BotProcess() for bot_id in BOT_REGISTRY
        }
        self._subscribers: set[WebSocket] = set()
        self._monitor_task: asyncio.Task | None = None
        self._last_statuses: dict[str, BotStatus] = {}
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        """Start the background process monitor."""
        self._monitor_task = asyncio.create_task(self._monitor_loop())
        logger.info("BotManager started — monitoring %d bots", len(BOT_REGISTRY))

    async def stop(self) -> None:
        """Stop the background process monitor."""
        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass
            self._monitor_task = None
        logger.info("BotManager stopped")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def get_all_statuses(self) -> list[BotInfo]:
        """Return current status for all registered bots."""
        results: list[BotInfo] = []
        for bot_id, config in BOT_REGISTRY.items():
            info = self._build_bot_info(bot_id, config)
            results.append(info)
        return results

    async def start_bot(self, bot_id: str) -> BotInfo:
        """Start a bot by launching its .bat file as a subprocess.

        Raises:
            KeyError: bot_id not found (404)
            RuntimeError: bot already running (409)
            OSError: subprocess launch failure (500)
        """
        if bot_id not in BOT_REGISTRY:
            raise KeyError(f"Bot '{bot_id}' not found in registry")

        config = BOT_REGISTRY[bot_id]
        proc = self._processes[bot_id]

        # Check if already running
        if proc.pid is not None and self._is_process_alive(proc.pid):
            raise RuntimeError(
                f"Bot '{bot_id}' is already running (PID {proc.pid})"
            )

        bat_path = self._project_root / config.bat_file
        if not bat_path.exists():
            raise OSError(f"Batch file not found: {bat_path}")

        async with self._lock:
            try:
                # Launch .bat file as subprocess on Windows
                process = subprocess.Popen(
                    str(bat_path),
                    shell=True,
                    cwd=str(self._project_root),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
                )
            except Exception as e:
                proc.error_reason = str(e)
                raise OSError(f"Failed to start bot '{bot_id}': {e}") from e

            # Wait 2 seconds to detect early exit
            await asyncio.sleep(2)

            if process.poll() is not None:
                exit_code = process.returncode
                proc.pid = None
                proc.start_time = None
                proc.error_reason = (
                    f"Process exited within 2s with code {exit_code}"
                )
                raise OSError(
                    f"Bot '{bot_id}' exited early (code {exit_code})"
                )

            # Process is alive — record it
            proc.pid = process.pid
            proc.start_time = time.time()
            proc.error_reason = None

        # Broadcast status change
        info = self._build_bot_info(bot_id, config)
        await self._broadcast_status(info)
        return info

    async def stop_bot(self, bot_id: str) -> BotInfo:
        """Stop a bot by terminating its process tree.

        Raises:
            KeyError: bot_id not found (404)
            RuntimeError: bot already stopped (409)
        """
        if bot_id not in BOT_REGISTRY:
            raise KeyError(f"Bot '{bot_id}' not found in registry")

        config = BOT_REGISTRY[bot_id]
        proc = self._processes[bot_id]

        # Check if already stopped
        if proc.pid is None or not self._is_process_alive(proc.pid):
            if proc.pid is None:
                raise RuntimeError(f"Bot '{bot_id}' is already stopped")
            # PID recorded but process is dead — clean up
            proc.pid = None
            proc.start_time = None
            raise RuntimeError(f"Bot '{bot_id}' is already stopped")

        async with self._lock:
            pid = proc.pid
            try:
                # Send terminate signal
                parent = psutil.Process(pid)
                parent.terminate()

                # Wait up to 10 seconds for graceful shutdown
                gone, alive = psutil.wait_procs(
                    [parent] + parent.children(recursive=True),
                    timeout=10,
                )

                # Force kill any remaining processes in the tree
                if alive:
                    for p in alive:
                        try:
                            p.kill()
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            pass

                    # Also use taskkill as fallback on Windows
                    try:
                        subprocess.run(
                            f"taskkill /F /T /PID {pid}",
                            shell=True,
                            capture_output=True,
                            timeout=5,
                        )
                    except Exception:
                        pass

            except psutil.NoSuchProcess:
                pass  # Already gone
            except psutil.AccessDenied as e:
                proc.error_reason = f"Access denied stopping PID {pid}: {e}"
            except Exception as e:
                proc.error_reason = f"Error stopping bot: {e}"
            finally:
                proc.pid = None
                proc.start_time = None

        # Broadcast status change
        info = self._build_bot_info(bot_id, config)
        await self._broadcast_status(info)
        return info

    async def subscribe_status(self, ws: WebSocket) -> None:
        """Subscribe a WebSocket client to bot status change notifications."""
        await ws.accept()
        self._subscribers.add(ws)
        try:
            # Send current statuses immediately
            statuses = await self.get_all_statuses()
            for info in statuses:
                await ws.send_json(
                    {"type": "bot_update", "data": info.model_dump()}
                )

            # Keep connection alive until client disconnects
            while True:
                # Wait for client messages (ping/pong or close)
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            self._subscribers.discard(ws)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _is_process_alive(self, pid: int) -> bool:
        """Check if a process with the given PID is still running."""
        try:
            return psutil.pid_exists(pid) and psutil.Process(pid).is_running()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    def _get_last_activity(self, config: BotConfig) -> int | None:
        """Get last modification time of the bot's state file as UTC epoch seconds."""
        if config.state_file is None:
            return None
        state_path = self._project_root / config.state_file
        try:
            return int(state_path.stat().st_mtime)
        except (OSError, ValueError):
            return None

    def _build_bot_info(self, bot_id: str, config: BotConfig) -> BotInfo:
        """Build a BotInfo object for the given bot."""
        proc = self._processes[bot_id]
        status: BotStatus
        uptime: int = 0
        error_reason: str | None = proc.error_reason

        if proc.pid is not None and self._is_process_alive(proc.pid):
            status = BotStatus.RUNNING
            if proc.start_time is not None:
                uptime = int(time.time() - proc.start_time)
        elif proc.pid is not None and not self._is_process_alive(proc.pid):
            # PID was recorded but process is gone — unknown/error state
            status = BotStatus.UNKNOWN
            if error_reason is None:
                error_reason = "Process disappeared unexpectedly"
        else:
            status = BotStatus.STOPPED

        return BotInfo(
            bot_id=bot_id,
            name=config.name,
            status=status,
            uptime_seconds=uptime,
            last_activity=self._get_last_activity(config),
            mode=config.mode,
            error_reason=error_reason,
        )

    async def _broadcast_status(self, info: BotInfo) -> None:
        """Broadcast a bot status update to all subscribed WebSocket clients."""
        message = {"type": "bot_update", "data": info.model_dump()}
        dead_subs: list[WebSocket] = []

        for ws in self._subscribers:
            try:
                await ws.send_json(message)
            except Exception:
                dead_subs.append(ws)

        for ws in dead_subs:
            self._subscribers.discard(ws)

    async def _monitor_loop(self) -> None:
        """Background task: check process statuses every 5 seconds and broadcast changes."""
        while True:
            try:
                await asyncio.sleep(5)
                await self._check_and_broadcast_changes()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Error in bot monitor loop: %s", e)
                await asyncio.sleep(5)

    async def _check_and_broadcast_changes(self) -> None:
        """Check all bot statuses and broadcast if any changed."""
        for bot_id, config in BOT_REGISTRY.items():
            info = self._build_bot_info(bot_id, config)
            current_status = info.status

            prev_status = self._last_statuses.get(bot_id)
            if prev_status != current_status:
                self._last_statuses[bot_id] = current_status
                # Clean up stale PID references
                proc = self._processes[bot_id]
                if (
                    proc.pid is not None
                    and not self._is_process_alive(proc.pid)
                    and current_status != BotStatus.RUNNING
                ):
                    proc.pid = None
                    proc.start_time = None
                    # Rebuild info after cleanup
                    info = self._build_bot_info(bot_id, config)

                await self._broadcast_status(info)
