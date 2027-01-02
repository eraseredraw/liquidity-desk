"""progress.py — наблюдаемость долгих CLI-прогонов.

Стандарт для desk.backfill, desk.hypotheses run, desk.forward tick:
- прогресс с elapsed и ETA (`[PROGRESS] name step=... done=k/n elapsed=..s eta=..s`);
- heartbeat-строка в лог каждые N секунд (`[HEARTBEAT] alive, step=..., elapsed=...`);
- flush после каждой строки (stdout/stderr и опциональный файл LD_PROGRESS_LOG);
- жёсткий таймаут цикла через signal.setitimer/SIGALRM (`hard_timeout`);
- единый таймаут на сетевой запрос (`http_timeout`, env LD_HTTP_TIMEOUT_SEC).

Модуль ничего не знает о торговой логике: только вывод, таймеры и часы.
"""
from __future__ import annotations

import contextlib
import math
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

ENV_HEARTBEAT_SEC = "LD_PROGRESS_HEARTBEAT_SEC"
ENV_TIMEOUT_SEC = "LD_RUN_TIMEOUT_SEC"
ENV_HTTP_TIMEOUT_SEC = "LD_HTTP_TIMEOUT_SEC"
ENV_LOG_FILE = "LD_PROGRESS_LOG"
DEFAULT_HEARTBEAT_SEC = 30.0
DEFAULT_HTTP_TIMEOUT_SEC = 15.0


class CycleTimeout(TimeoutError):
    """Жёсткий таймаут цикла/прогона (signal.alarm)."""


def _env_positive_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return float(default)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return float(default)
    return val if math.isfinite(val) and val > 0 else float(default)


def heartbeat_interval(default: float = DEFAULT_HEARTBEAT_SEC) -> float:
    return _env_positive_float(ENV_HEARTBEAT_SEC, default)


def http_timeout(default: float = DEFAULT_HTTP_TIMEOUT_SEC) -> float:
    """Таймаут на один сетевой запрос; LD_HTTP_TIMEOUT_SEC переопределяет."""
    return _env_positive_float(ENV_HTTP_TIMEOUT_SEC, default)


def resolve_timeout(cli_value: Any = None, default: float = 1800.0, *,
                    env_names: tuple[str, ...] = ()) -> float:
    """Приоритет: --timeout > env_names > LD_RUN_TIMEOUT_SEC > default."""
    if cli_value is not None:
        try:
            val = float(cli_value)
        except (TypeError, ValueError):
            val = 0.0
        if math.isfinite(val) and val > 0:
            return val
    for name in tuple(env_names) + (ENV_TIMEOUT_SEC,):
        raw = os.environ.get(name, "").strip()
        if not raw:
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(val) and val > 0:
            return val
    return float(default)


def _log_path(path: str | Path | None) -> Path | None:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_LOG_FILE, "").strip()
    return Path(env) if env else None


def log_line(message: str, *, stream: Any = None, log_path: str | Path | None = None,
             now: datetime | None = None) -> str:
    """Напечатать строку с немедленным flush (и дубль в файл, если задан)."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"{stamp} {message}"
    out = stream if stream is not None else sys.stderr
    try:
        out.write(line + "\n")
        out.flush()
    except Exception:
        pass
    path = _log_path(log_path)
    if path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
        except OSError:
            pass
    return line


class Progress:
    """Прогресс + фоновый heartbeat + flush лога.

    Поток heartbeat — daemon: он пишет строку раз в heartbeat_sec, даже если
    текущий шаг (сеть/расчёт) завис. heartbeat_sec <= 0 отключает поток.
    """

    def __init__(self, name: str, *, total: int | None = None, stream: Any = None,
                 heartbeat_sec: float | None = None,
                 log_path: str | Path | None = None,
                 clock: Callable[[], float] | None = None):
        self.name = str(name)
        self.total = int(total) if isinstance(total, int) and total > 0 else None
        self.done = 0
        self.step = "start"
        self.stream = stream
        self.log_path = log_path
        self.heartbeat_sec = (heartbeat_interval() if heartbeat_sec is None
                              else float(heartbeat_sec))
        self._clock = clock or time.monotonic
        self._started = self._clock()
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._closed = False

    def elapsed(self) -> float:
        return max(0.0, self._clock() - self._started)

    def _eta_text(self) -> str:
        if self.total is None:
            return "—"
        remaining = max(0, self.total - self.done)
        if remaining == 0:
            return "0.0s"
        if self.done <= 0:
            return "—"
        elapsed = self.elapsed()
        if elapsed <= 0:
            return "—"
        rate = self.done / elapsed
        if rate <= 0:
            return "—"
        return f"{remaining / rate:.1f}s"

    def log(self, message: str) -> None:
        with self._lock:
            log_line(message, stream=self.stream, log_path=self.log_path)

    def _progress_line(self, message: str = "") -> str:
        total = str(self.total) if self.total is not None else "?"
        line = (f"[PROGRESS] {self.name} step={self.step} "
                f"done={self.done}/{total} elapsed={self.elapsed():.1f}s "
                f"eta={self._eta_text()}")
        if message:
            line += f" {message}"
        return line

    def _emit_progress(self, message: str = "") -> None:
        log_line(self._progress_line(message), stream=self.stream,
                 log_path=self.log_path)

    def _emit_heartbeat(self) -> None:
        log_line(f"[HEARTBEAT] alive, step={self.step}, "
                 f"elapsed={self.elapsed():.1f}s",
                 stream=self.stream, log_path=self.log_path)

    def update(self, step: str | None = None, *, done: int | None = None,
               total: int | None = None, message: str = "") -> None:
        with self._lock:
            if step is not None:
                self.step = str(step)
            if total is not None:
                try:
                    val = int(total)
                except (TypeError, ValueError):
                    val = 0
                self.total = val if val > 0 else None
            if done is not None:
                try:
                    self.done = max(0, int(done))
                except (TypeError, ValueError):
                    pass
            self._emit_progress(message)

    def advance(self, step: str | None = None, *, message: str = "") -> None:
        with self._lock:
            if step is not None:
                self.step = str(step)
            self.done += 1
            self._emit_progress(message)

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(self.heartbeat_sec):
            with self._lock:
                if self._closed:
                    return
                self._emit_heartbeat()

    def start(self) -> "Progress":
        with self._lock:
            if self._closed:
                return self
            self._emit_progress("start")
            if self.heartbeat_sec > 0 and self._thread is None:
                self._thread = threading.Thread(
                    target=self._heartbeat_loop, daemon=True,
                    name=f"progress-heartbeat-{self.name}")
                self._thread.start()
        return self

    def stop(self) -> None:
        thread = None
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stop.set()
            thread = self._thread
            self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def __enter__(self) -> "Progress":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> bool:
        with self._lock:
            if not self._closed:
                status = "stopped" if exc_type is not None else "done"
                if exc_type is not None:
                    self._emit_progress(f"{status} error={exc_type.__name__}")
                else:
                    self._emit_progress(status)
        self.stop()
        return False


@contextlib.contextmanager
def hard_timeout(seconds: float | None, *, label: str = "cycle") -> Iterator[None]:
    """Жёсткий таймаут блока через SIGALRM/setitimer (main thread, POSIX).

    В фоновом потоке или без SIGALRM — no-op: там границу держат таймауты
    сетевых запросов и heartbeat.
    """
    if seconds is None:
        yield
        return
    try:
        limit = float(seconds)
    except (TypeError, ValueError):
        yield
        return
    if limit <= 0 or not hasattr(signal, "SIGALRM") \
            or not hasattr(signal, "setitimer") \
            or threading.current_thread() is not threading.main_thread():
        yield
        return

    def _on_alarm(signum: int, frame: Any) -> None:
        raise CycleTimeout(f"{label}: жёсткий таймаут {limit:g} с")

    prev_handler = signal.getsignal(signal.SIGALRM)
    prev_timer = signal.getitimer(signal.ITIMER_REAL)
    signal.signal(signal.SIGALRM, _on_alarm)
    signal.setitimer(signal.ITIMER_REAL, limit)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, prev_handler)
        if prev_timer and prev_timer[0] > 0:
            signal.setitimer(signal.ITIMER_REAL, prev_timer[0], prev_timer[1])
