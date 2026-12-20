"""A small full-screen checklist for the terminal (no extra libraries).

Keys: Up/Down or j/k move, Home = top, End = Continue, Space or Enter cycles the item's marks (+ ↑ ✓ ✗)
or, on the Continue row at the end, runs; Left/Right or h/l change the
source (release / build / ...), a / n = all / no installs and upgrades,
q or Esc = cancel.
"""

import os
import re
import shutil
import sys

# ─── Terminal input ─────────────────────────────────────────────────────────

if os.name == "nt":
    import msvcrt

    def enable_vt() -> None:
        # Turn on ANSI escape handling in the Windows console
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)

    class _Keys:
        def __enter__(self):
            enable_vt()
            return self

        def __exit__(self, *exc):
            return False

        def read(self) -> str:
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                return {"H": "up", "P": "down", "K": "left", "M": "right",
                        "G": "home", "O": "end"}.get(msvcrt.getwch(), "")
            # Ctrl+C cancels; Ctrl+Z (no job control on Windows) does nothing
            return {"\r": "enter", "\x1b": "esc", " ": "space", "\x03": "esc", "\x1a": ""}.get(ch, ch)

        def pending(self) -> bool:
            return msvcrt.kbhit()

        def drain(self) -> None:
            while msvcrt.kbhit():
                msvcrt.getwch()

        def suspend(self) -> None:
            pass
else:
    import select
    import termios
    import tty

    def enable_vt() -> None:
        pass

    # What follows ESC for each key, in the forms terminals send
    _SEQUENCES = {
        "[A": "up", "[B": "down", "[D": "left", "[C": "right",
        "OA": "up", "OB": "down", "OD": "left", "OC": "right",
        "[H": "home", "OH": "home", "[1~": "home", "[7~": "home",
        "[F": "end", "OF": "end", "[4~": "end", "[8~": "end",
    }

    class _Keys:
        def __enter__(self):
            self.fd = sys.stdin.fileno()
            self.saved = termios.tcgetattr(self.fd)
            tty.setraw(self.fd)
            return self

        def __exit__(self, *exc):
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.saved)
            return False

        def read(self) -> str:
            ch = os.read(self.fd, 1).decode(errors="ignore")
            if ch == "\x1b":
                # Keys send ESC + a sequence (arrows ESC [ A, Home ESC [ H or
                # ESC [ 1 ~ ...); a lone Esc sends nothing more
                seq = ""
                while len(seq) < 6 and select.select([self.fd], [], [], 0.05)[0]:
                    seq += os.read(self.fd, 1).decode(errors="ignore")
                    if len(seq) >= 2 and (seq[-1].isalpha() or seq[-1] == "~"):
                        break
                if not seq:
                    return "esc"
                return _SEQUENCES.get(seq, "")
            return {"\r": "enter", "\n": "enter", " ": "space", "\x03": "esc",
                    "\x1a": "suspend"}.get(ch, ch)

        def pending(self) -> bool:
            return bool(select.select([self.fd], [], [], 0)[0])

        def drain(self) -> None:
            while self.pending():
                os.read(self.fd, 1024)

        def suspend(self) -> None:
            """Ctrl+Z: give the terminal back, stop, and take it again after fg
            (raw mode turns Ctrl+Z into a key, so it's done here)."""
            import signal
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.saved)
            sys.stdout.write("\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()
            os.kill(os.getpid(), signal.SIGTSTP)
            tty.setraw(self.fd)
            sys.stdout.write("\x1b[?1049h\x1b[?25l")


# ─── Checklist ──────────────────────────────────────────────────────────────

RESET, BOLD, DIM, REV = "\x1b[0m", "\x1b[1m", "\x1b[2m", "\x1b[7m"
GREEN, YELLOW, CYAN, RED = "\x1b[32m", "\x1b[33m", "\x1b[36m", "\x1b[31m"


# ─── Tab title ──────────────────────────────────────────────────────────────
# Programs this runs can rename the terminal tab, even with their output
# captured (Node apps like claude set it to their name), and leave it so:
# the title is set again after each one, and the old one restored at exit.

_title = ""
_old_title: str | None = None


def _apply_title(text: str) -> None:
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW(text)
    elif sys.stdout.isatty():
        sys.stdout.write(f"\x1b]0;{text}\x07")
        sys.stdout.flush()


def set_title(text: str) -> None:
    """Names the tab for this run; the old name comes back at exit."""
    global _title, _old_title
    if _old_title is None:
        if os.name == "nt":
            import ctypes
            buf = ctypes.create_unicode_buffer(1024)
            _old_title = buf.value if ctypes.windll.kernel32.GetConsoleTitleW(buf, 1024) else ""
        else:
            _old_title = ""
            if sys.stdout.isatty():  # (xterm's title stack: pushed now, popped at exit)
                sys.stdout.write("\x1b[22;0t")
        import atexit
        atexit.register(restore_title)
    _title = text
    _apply_title(text)


def keep_title() -> None:
    """After a program ran: this run's title again, whatever it set."""
    if _title:
        _apply_title(_title)


def restore_title() -> None:
    global _title
    if not _title:
        return
    _title = ""
    if os.name == "nt":
        _apply_title(_old_title or "")
    elif sys.stdout.isatty():
        sys.stdout.write("\x1b[23;0t")
        sys.stdout.flush()


_ANSI = re.compile(r"(\x1b\[[0-9;?]*[A-Za-z])")


def fit(text: str, width: int) -> str:
    """Cuts text to `width` visible characters (colour codes don't count)."""
    if len(_ANSI.sub("", text)) <= width:
        return text
    out, left = [], max(width - 1, 0)
    for part in _ANSI.split(text):
        if _ANSI.fullmatch(part):
            out.append(part)
        elif left > 0:
            out.append(part[:left])
            left -= len(part[:left])
    return "".join(out) + "…" + RESET


_fit = fit


def _summary(items) -> str:
    """What Continue will do, e.g. "2 to install · 1 to remove"."""
    counts = {"+": 0, "↑": 0, "✗": 0}
    for it in items:
        m = it.mark()
        if m in counts:
            counts[m] += 1
    words = {"+": "to install", "↑": "to upgrade", "✗": "to remove"}
    parts = [f"{n} {words[m]}" for m, n in counts.items() if n]
    return " · ".join(parts) or "nothing selected"


def checklist(items, title: str, on_change=None) -> bool:
    """Shows the items (objects with .group, .label, .status, .tone, .mark(),
    .cycle(), .pick_method(), .methods, .method, .locked, .note) and lets the
    user edit them in place, then pick Continue at the end.
    on_change(items) runs after every edit (to update dependencies).
    Returns True for Continue, False if cancelled."""
    rows = []  # ("group", name) | ("item", item) | ("gap", None) | ("continue", None)
    last_group = None
    for item in items:
        if item.group != last_group:
            rows.append(("group", item.group))
            last_group = item.group
        rows.append(("item", item))
    if not rows:
        return False
    rows += [("gap", None), ("continue", None)]
    selectable = [i for i, (kind, _) in enumerate(rows) if kind in ("item", "continue")]
    cursor, top = 0, 0
    out = sys.stdout

    def draw() -> None:
        nonlocal top
        width, height = shutil.get_terminal_size((100, 30))
        body = max(height - 5, 3)
        row_index = selectable[cursor]
        if row_index < top:
            top = row_index - (1 if row_index and rows[row_index - 1][0] == "group" else 0)
        elif row_index >= top + body:
            top = row_index - body + 1
        lines = [f"{BOLD}{_fit(title, width)}{RESET}",
                 f"{DIM}{_fit('Space/Enter cycle: + install  ↑ upgrade  ✓ keep  ✗ remove'
                              '   ←/→ source   a all  n none   q quit', width)}{RESET}"]
        for i in range(top, min(top + body, len(rows))):
            kind, value = rows[i]
            pointer = f"{BOLD}›{RESET}" if i == row_index else " "
            if kind == "group":
                lines.append(f"{CYAN}{BOLD}{_fit(value, width)}{RESET}")
                continue
            if kind == "gap":
                lines.append("")
                continue
            if kind == "continue":
                button = f"{REV}{BOLD} Continue {RESET}" if i == row_index else f"{BOLD}[ Continue ]{RESET}"
                lines.append(f"{pointer} {button}  {DIM}{_fit(_summary(items), max(width - 18, 10))}{RESET}")
                continue
            item = value
            mark = item.mark()
            box = {"✗": f"{RED}[✗]{RESET}", "↑": f"{YELLOW}[↑]{RESET}", "✓": f"{GREEN}[✓]{RESET}",
                   "+": f"{GREEN}[+]{RESET}"}.get(mark, f"[{mark}]")
            if item.locked and mark != "✓":
                box = f"{DIM}[{mark}]{RESET}"  # (needed by another item: can't change)
            source = ""
            if len(item.methods) > 1:
                source = "  ".join(
                    (f"{REV}{m}{RESET}" if n == item.method else f"{DIM}{m}{RESET}")
                    for n, m in enumerate(item.methods))
            elif item.methods:
                source = f"{DIM}{item.methods[0]}{RESET}"
            colour = {"ok": GREEN, "update": YELLOW, "missing": "", "error": RED}.get(item.tone, "")
            label = _fit(item.label, 30).ljust(30)
            status = _fit(item.status, max(width - 62, 10)).ljust(max(width - 62, 10))
            lines.append(f"{pointer} {box} {label} {colour}{status}{RESET} {source}")
        kind, value = rows[row_index]
        note = value.note if kind == "item" else ""
        lines.append("")
        lines.append(f"{DIM}{_fit(note, width)}{RESET}" if note else "")
        out.write("\x1b[H\x1b[2J" + "\r\n".join(lines))
        out.flush()

    out.write("\x1b[?1049h\x1b[?25l")  # alternate screen, hide cursor
    try:
        with _Keys() as keys:
            while True:
                draw()
                key = keys.read()
                if keys.pending():
                    # More input already waiting right after a key: a paste
                    # (Ctrl+V, right-click), not typing. Ignored, so pasted
                    # text can't change items or press Continue.
                    keys.drain()
                    continue
                if key == "suspend":
                    keys.suspend()
                    continue
                kind, item = rows[selectable[cursor]]
                if key in ("up", "k"):
                    cursor = max(cursor - 1, 0)
                elif key in ("down", "j"):
                    cursor = min(cursor + 1, len(selectable) - 1)
                elif key == "home":
                    cursor, top = 0, 0
                elif key == "end":  # (the Continue row)
                    cursor = len(selectable) - 1
                elif key in ("space", "enter"):
                    if kind == "continue":
                        return True
                    item.cycle()
                elif key in ("left", "h") and item and len(item.methods) > 1:
                    item.method = (item.method - 1) % len(item.methods)
                    item.pick_method()
                elif key in ("right", "l") and item and len(item.methods) > 1:
                    item.method = (item.method + 1) % len(item.methods)
                    item.pick_method()
                elif key == "a":  # install/upgrade everything; marked removals stay
                    for _, it in (r for r in rows if r[0] == "item"):
                        if not it.locked and it.tone != "ok" and not it.removing:
                            it.checked = True
                elif key == "n":  # no installs/upgrades; marked removals stay
                    for _, it in (r for r in rows if r[0] == "item"):
                        if not it.locked:
                            it.checked = False
                elif key in ("esc", "q"):
                    return False
                if on_change:
                    on_change(items)
    finally:
        out.write("\x1b[?25h\x1b[?1049l")  # show cursor, main screen
        out.flush()
