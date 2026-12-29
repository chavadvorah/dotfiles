"""Tests for ask_guard.py: python -I test_ask_guard.py"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HOOK = Path(__file__).with_name("ask_guard.py")


def entry(kind, content, **extra):
    return json.dumps({"type": kind, "message": {"role": kind, "content": content}, **extra})


def run(lines):
    with tempfile.TemporaryDirectory() as d:
        t = Path(d) / "t.jsonl"
        t.write_text("\n".join(lines) + "\n", encoding="utf-8")
        # notify.py is not beside the copy under test: no toast during tests.
        hook = Path(d) / "ask_guard.py"
        hook.write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
        p = subprocess.run([sys.executable, "-I", str(hook)], input=json.dumps({"transcript_path": str(t)}).encode(),
                           capture_output=True)
        return p.returncode, p.stderr.decode()


def text(n):
    return [{"type": "text", "text": "x" * n}]


CASES = [
    ("no text before the question", [entry("user", "hi"), entry("assistant", [{"type": "tool_use"}])], 0),
    ("short framing", [entry("user", "hi"), entry("assistant", text(200))], 0),
    ("long text", [entry("user", "hi"), entry("assistant", text(500))], 2),
    ("long text over several entries", [entry("user", "hi"), entry("assistant", text(200)),
                                        entry("user", [{"type": "tool_result", "content": "ok"}]),
                                        entry("assistant", text(200))], 2),
    ("long text before the last user message only", [entry("user", "hi"), entry("assistant", text(900)),
                                                      entry("user", [{"type": "text", "text": "next"}]),
                                                      entry("assistant", text(100))], 0),
    ("meta user entries don't end the turn", [entry("user", "hi"), entry("assistant", text(400)),
                                              entry("user", "note", isMeta=True)], 2),
    ("a message sent mid-turn ends the turn's text", [entry("user", "hi"), entry("assistant", text(900)),
                                                      json.dumps({"type": "queue-operation", "operation": "enqueue", "content": "more"}),
                                                      entry("assistant", text(100))], 0),
    ("missing transcript", [], 0),
]


def main():
    bad = 0
    for name, lines, want in CASES:
        code, err = run(lines)
        ok = code == want and (want == 0 or "Blocked" in err)
        print(("ok   " if ok else "FAIL ") + f"{name}: exit {code}")
        bad += not ok
    print(f"{len(CASES) - bad}/{len(CASES)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
