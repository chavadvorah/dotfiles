"""Claude Code hook (PreToolUse:AskUserQuestion): blocks a question that follows long text in the same turn.

While the question dialog is open the user may see only the dialog, not the text written before it, so a question
that depends on that text can't be answered (2026-12-28: crafting steps written before a question went unseen twice).
Allowed questions go on to notify.py's desktop notification. Exit 2 blocks, with the reason on stderr.
"""
import json
import subprocess
import sys
from pathlib import Path

# Characters of text since the user's last message that may come before a question: a line of framing, not content.
LIMIT = 300


def prompt_text(entry):
    """The text of a user's own message, or None for tool results and non-user entries. A message sent while Claude
    works is recorded as a queue operation, not a user entry."""
    if entry.get("type") == "queue-operation" and entry.get("operation") in ("enqueue", "popAll"):
        return entry.get("content") if isinstance(entry.get("content"), str) and entry.get("content") else None
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain"):
        return None
    c = (entry.get("message") or {}).get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            return None
        return "".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
    return None


def text_since_prompt(path):
    """Characters of assistant text after the last user message in the transcript at path."""
    total = 0
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return 0
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if prompt_text(e) is not None:
            break
        if e.get("type") == "assistant" and not e.get("isSidechain"):
            for b in (e.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "text":
                    total += len(b.get("text", "").strip())
    return total


def main():
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw.decode("utf-8", "replace") or "{}")
    except ValueError:
        data = {}
    n = text_since_prompt(data.get("transcript_path") or "")
    if n > LIMIT:
        sys.stderr.write(
            f"Blocked: {n} characters of text come before this question in this turn, and the question dialog can hide "
            "them. Put what the user needs to decide into the question and its option descriptions, or end the turn "
            "with the text and ask in a later turn (CLAUDE.md).\n")
        return 2
    notify = Path(__file__).with_name("notify.py")
    if notify.exists():
        try:
            subprocess.run([sys.executable, "-I", str(notify)], input=raw, timeout=14)
        except (OSError, subprocess.SubprocessError):
            pass
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception:
        code = 0
    sys.exit(code)
