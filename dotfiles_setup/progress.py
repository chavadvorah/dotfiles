"""Live progress for checks that run in parallel. Finished checks print as
normal lines, so the terminal scrolls as usual; the checks still running
show below them as "Checking X …" and are redrawn in place.

Outside a terminal it prints only the title, so piped output stays clean.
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
        self.lock = threading.Lock()
        self.running: dict[int, str] = {}   # id -> label, in start order
        self.total = self.done_count = self.expected = 0
        self.shown = 0                      # rows of the live part drawn last time
        self.next_id = 0
        if self.on:
            enable_vt()
            out.write(f"\x1b[?25l{BOLD}{title}{RESET}\n")  # cursor hidden while redrawing
        else:
            out.write(f"{title} …\n")
        out.flush()

    def __enter__(self) -> "Live":
        return self

    def __exit__(self, *exc) -> bool:
        self.close()
        return False

    def expect(self, count: int) -> None:
        """Announces checks about to start, so the counter shows the total."""
        with self.lock:
            self.expected += count

    def start(self, label: str) -> int:
        with self.lock:
            n = self.next_id = self.next_id + 1
            self.running[n] = label
            self.total += 1
            self._draw()
            return n

    def finish(self, n: int, text: str, tone: str = "ok") -> None:
        with self.lock:
            self.running.pop(n, None)
            self.done_count += 1
            self._draw(f"  {text} {MARKS.get(tone, '')}")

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

    def _clear_live(self) -> str:
        up = f"\x1b[{self.shown}F" if self.shown else "\r"
        self.shown = 0
        return up + "\x1b[J"

    def _draw(self, finished: str | None = None) -> None:
        """Prints `finished` for good, then redraws the running checks below it."""
        if not self.on:
            return
        width, height = shutil.get_terminal_size((100, 30))
        total = max(self.total, self.expected)
        live = [f"{DIM}  Checking {label} …{RESET}" for label in self.running.values()]
        live = live[:max(height - 3, 1)] + [f"{DIM}  {self.done_count}/{total}{RESET}"]
        # Each line fits one row, so the next redraw knows how far up to go
        text = self._clear_live()
        if finished:
            text += fit(finished, width - 1) + "\n"
        text += "\n".join(fit(l, width - 1) for l in live) + "\n"
        self.out.write(text)
        self.out.flush()
        self.shown = len(live)

    def close(self) -> None:
        if not self.on:
            return
        with self.lock:
            self.out.write(self._clear_live() + "\x1b[?25h")
            self.out.flush()
            self.on = False
