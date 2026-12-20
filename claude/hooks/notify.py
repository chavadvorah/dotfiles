"""Claude Code hook (Stop, PreToolUse:AskUserQuestion): desktop notification.

Windows: toast.ps1 (silent, stays until dismissed, skipped when this session's
terminal is in front). Linux: notify-send, if installed. Always exits 0.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def main():
    raw = sys.stdin.buffer.read()
    if os.name == "nt":
        script = Path(__file__).with_name("toast.ps1")
        subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(script)], input=raw, timeout=12)
        return
    if not shutil.which("notify-send"):
        return
    data = json.loads(raw.decode("utf-8", "replace") or "{}")
    cwd = data.get("cwd") or os.getcwd()
    if data.get("hook_event_name") == "PreToolUse":
        title = "Question waiting"
        try:
            body = data["tool_input"]["questions"][0]["question"]
        except (KeyError, IndexError, TypeError):
            body = f"Session: {cwd}"
        if len(body) > 160:
            body = body[:157] + "..."
    else:
        title, body = "Finished", f"Session: {cwd}"
    subprocess.run(["notify-send", "-a", "Claude Code", "-u", "critical",
                    f"Claude Code: {title}", body], timeout=5)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
