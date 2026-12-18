"""Live progress for checks that run in parallel: each running check shows as
"Checking X …" and is replaced by its result; the block is erased when done.

Outside a terminal it prints nothing, so piped output and --list stay clean.
"""

import shutil
import sys
import threading

from .tui import BOLD, DIM, GREEN, RED, RESET, YELLOW, enable_vt, fit

MARKS = {"ok": f"{GREEN}✓{RESET}", "update": f"{YELLOW}↑{RESET}",
         "missing": f"{DIM}–{RESET}", "error": f"{RED}✗{RESET}"}


class Live:
    def __init__(self, title: str, out=None):
        self.out = out = out or sys.stdout
        self.on = out.isatty()
        self.title = title
        self.lock = threading.Lock()
        self.running: dict[int, str] = {}   # id -> label, in start order
        self.finished: list[str] = []       # result lines, in finish order
        self.total = self.done_count = self.expected = 0
        self.shown = 0                      # rows drawn last time
        self.next_id = 0
        if self.on:
            enable_vt()
            out.write("\x1b[?25l")  # hide the cursor while redrawing
        else:
            out.write(f"{title} …\n")
            out.flush()

    def __enter__(self) -> "Live":
        return self

    def __exit__(self, *exc) -> bool:
        self.close()
        return False

    def start(self, label: str) -> int:
        with self.lock:
            n = self.next_id = self.next_id + 1
            self.running[n] = label
            self.total += 1
            self._draw()
            return n

    def expect(self, count: int) -> None:
        """Announces checks about to start, so the counter shows the total."""
        with self.lock:
            self.expected += count

    def finish(self, n: int, text: str, tone: str = "ok") -> None:
        with self.lock:
            self.running.pop(n, None)
            self.finished.append(f"  {text} {MARKS.get(tone, '')}")
            self.done_count += 1
            self._draw()

    def task(self, label: str, fn, *args, result=None):
        """Runs fn(*args) as one check; result(value) -> (text, tone) words
        the finished line (default: "<label> ✓")."""
        n = self.start(label)
        try:
            value = fn(*args)
        except Exception:
            self.finish(n, f"{label}: check failed", "error")
            raise
        text, tone = result(value) if result else (label, "ok")
        self.finish(n, text, tone)
        return value

    def _draw(self) -> None:
        if not self.on:
            return
        width, height = shutil.get_terminal_size((100, 30))
        room = max(min(height - 2, 24), 3)
        running = [f"{DIM}  Checking {label} …{RESET}" for label in self.running.values()]
        running = running[:room - 1]
        total = max(self.total, self.expected)
        lines = [f"{BOLD}{self.title}{RESET} {DIM}{self.done_count}/{total}{RESET}"]
        lines += self.finished[-(room - 1 - len(running)):] if room - 1 > len(running) else []
        lines += running
        # Fit each line to one row, so the next redraw knows how far up to go
        lines = [fit(l, width - 1) for l in lines]
        up = f"\x1b[{self.shown}F" if self.shown else "\r"
        self.out.write(up + "\x1b[J" + "\n".join(lines) + "\n")
        self.out.flush()
        self.shown = len(lines)

    def close(self) -> None:
        if not self.on:
            return
        with self.lock:
            up = f"\x1b[{self.shown}F" if self.shown else "\r"
            self.out.write(up + "\x1b[J\x1b[?25h")
            self.out.flush()
            self.shown = 0
            self.on = False
