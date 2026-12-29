"""Tests for notify.py's will_resume: python test_notify.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from notify import will_resume  # noqa: E402


def stop(tasks=None, crons=None):
    return {"hook_event_name": "Stop", "background_tasks": tasks, "session_crons": crons}


RUNNING = {"id": "a", "type": "shell", "status": "running"}
DONE = {"id": "b", "type": "shell", "status": "completed"}
CRON = {"id": "c", "schedule": "5 14 * * *", "recurring": False}

CASES = [
    ("nothing pending", stop([], []), False),
    ("fields missing", {"hook_event_name": "Stop"}, False),
    ("shell running", stop([RUNNING], []), True),
    ("monitor running", stop([{**RUNNING, "type": "monitor"}], []), True),
    ("only ended tasks", stop([DONE], []), False),
    ("ended and running", stop([DONE, RUNNING], []), True),
    ("wake-up scheduled", stop([], [CRON]), True),
    ("question while running", {**stop([RUNNING], [CRON]), "hook_event_name": "PreToolUse"}, False),
]


def main():
    bad = 0
    for name, data, want in CASES:
        ok = will_resume(data) == want
        print(("ok   " if ok else "FAIL ") + name)
        bad += not ok
    print(f"{len(CASES) - bad}/{len(CASES)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
