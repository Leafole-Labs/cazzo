from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field


def _fmt_bytes(n: float) -> str:
    units = ['B', 'KiB', 'MiB', 'GiB']
    v = float(max(0, n))
    for u in units:
        if v < 1024 or u == units[-1]:
            if u == 'B':
                return f"{int(v)} {u}"
            return f"{v:.1f} {u}"
        v /= 1024
    return f"{n:.1f} B"


@dataclass
class ProgressState:
    phase: str = ''
    total_objects: int = 0
    done_objects: int = 0
    total_bytes: int | None = None
    done_bytes: int = 0
    started_at: float = field(default_factory=time.time)
    last_update_at: float = 0.0


class ProgressReporter:
    def __init__(self, enabled: bool | None = None, stream=None, min_interval: float = 0.1):
        self.stream = stream or sys.stderr
        self.enabled = (self.stream.isatty() if enabled is None else enabled)
        self.min_interval = min_interval
        self.state = ProgressState()
        self._last_line_len = 0
        self._finished_line = False

    def start(self, phase: str, *, total_objects: int = 0, total_bytes: int | None = None) -> None:
        self.state = ProgressState(phase=phase, total_objects=max(0, int(total_objects)), total_bytes=(int(total_bytes) if total_bytes is not None else None), started_at=time.time())
        self._finished_line = False
        self._render(force=True)

    def update(self, *, phase: str | None = None, objects_delta: int = 0, bytes_delta: int = 0, done_objects: int | None = None, done_bytes: int | None = None, total_objects: int | None = None, total_bytes: int | None = None) -> None:
        s = self.state
        if phase is not None:
            s.phase = phase
        if total_objects is not None:
            s.total_objects = max(0, int(total_objects))
        if total_bytes is not None:
            s.total_bytes = max(0, int(total_bytes))
        if done_objects is not None:
            s.done_objects = max(0, int(done_objects))
        else:
            s.done_objects = max(0, s.done_objects + int(objects_delta))
        if done_bytes is not None:
            s.done_bytes = max(0, int(done_bytes))
        else:
            s.done_bytes = max(0, s.done_bytes + int(bytes_delta))
        # clamp
        if s.total_objects and s.done_objects > s.total_objects:
            s.done_objects = s.total_objects
        if s.total_bytes is not None and s.done_bytes > s.total_bytes:
            # don't exceed known total
            s.done_bytes = s.total_bytes
        self._render(force=False)

    def done(self, message: str | None = None) -> None:
        self._render(force=True, final=True)
        if self.enabled:
            self.stream.write('\n')
            self.stream.flush()
        elif message:
            self.stream.write(message + '\n')
            self.stream.flush()
        self._finished_line = True

    def log(self, message: str) -> None:
        # print a normal line without breaking progress line
        if self.enabled and not self._finished_line:
            self.stream.write('\r' + (' ' * self._last_line_len) + '\r')
        self.stream.write(message + '\n')
        self.stream.flush()
        if self.enabled and not self._finished_line:
            self._render(force=True)

    def _render(self, *, force: bool, final: bool = False) -> None:
        now = time.time()
        s = self.state
        if not force and (now - s.last_update_at) < self.min_interval:
            return
        # in non-interactive mode, throttle to periodic messages (unless forced/final)
        if (not self.enabled) and (not force) and (not final):
            last = getattr(self, '_last_plain_at', 0.0)
            last_pct = getattr(self, '_last_plain_pct', -1.0)
            pct_now = None
            if s.total_bytes:
                pct_now = (s.done_bytes / s.total_bytes) * 100.0 if s.total_bytes else 100.0
            elif s.total_objects:
                pct_now = (s.done_objects / s.total_objects) * 100.0 if s.total_objects else 100.0
            if (now - last) < 2.0 and not (pct_now is not None and (pct_now - last_pct) >= 10.0):
                return
            self._last_plain_at = now
            if pct_now is not None:
                self._last_plain_pct = pct_now
        s.last_update_at = now
        elapsed = max(0.001, now - s.started_at)
        speed = s.done_bytes / elapsed
        parts = [s.phase or 'Progress']
        # percent/objects
        if s.total_bytes is not None and s.total_bytes > 0:
            pct = min(100.0, (s.done_bytes / s.total_bytes) * 100.0)
            parts.append(f"{pct:5.1f}%")
        elif s.total_bytes == 0:
            parts.append("100.0%")
        elif s.total_objects:
            pct = min(100.0, (s.done_objects / s.total_objects) * 100.0)
            parts.append(f"{pct:5.1f}%")
        elif s.total_objects == 0 and s.phase:
            parts.append("100.0%")
        if s.total_objects:
            parts.append(f"({s.done_objects}/{s.total_objects})")
        if s.total_bytes is not None:
            parts.append(f"{_fmt_bytes(s.done_bytes)}/{_fmt_bytes(s.total_bytes)}")
        elif s.done_bytes:
            parts.append(_fmt_bytes(s.done_bytes))
        if s.done_bytes > 0:
            parts.append(f"{_fmt_bytes(speed)}/s")
            if s.total_bytes and speed > 0 and s.done_bytes <= s.total_bytes:
                eta = max(0, int((s.total_bytes - s.done_bytes) / speed))
                parts.append(f"ETA {eta}s")
        line = '  ' + ' - '.join(parts)
        if self.enabled:
            pad = max(0, self._last_line_len - len(line))
            self.stream.write('\r' + line + (' ' * pad))
            self.stream.flush()
            self._last_line_len = len(line)
        else:
            self.stream.write(line + '\n')
            self.stream.flush()
