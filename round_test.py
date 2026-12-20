"""Offline process-boundary tests. No live state, Codex requests or configuration changes."""

import json
import shutil
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path

from guard import BASE, update

with tempfile.TemporaryDirectory(dir=BASE) as folder:
    sandbox = Path(folder) / BASE.name
    sandbox.mkdir()
    for script in ["meter.py", "guard.py", "gate.py", "control.py"]:
        shutil.copyfile(BASE / script, sandbox / script)

    def run(event, thread=BASE.name):
        data = dict(hook_event_name=event, session_id=thread)
        p = sp.run(
            [sys.executable, str(sandbox / "gate.py")],
            cwd=sandbox,
            input=json.dumps(data).encode(),
            capture_output=True,
            check=True,
            timeout=8,
        )
        return json.loads(p.stdout) if p.stdout else {}

    state = {}

    def tick(a, b, allow=True, offset=0):
        global state
        t = int(time.time()) + offset
        r = dict(
            allowed=allow,
            blocked=False,
            primary=dict(usedPercent=a, resetsAt=t + 600, windowDurationMins=300),
            secondary=dict(usedPercent=b, resetsAt=t + 6000, windowDurationMins=10080),
        )
        state, events = update(state, r, t)
        (sandbox / "status.json").write_text(json.dumps(state))
        if events:
            with (sandbox / "notices.log").open("a") as f:
                f.write(str(events) + "\n")

    tick(65, 10)
    assert run("UserPromptSubmit")["hookSpecificOutput"]["additionalContext"]
    assert not run("PreModelRequest")
    tick(70, 10)
    assert "30%" in run("PreToolUse")["hookSpecificOutput"]["additionalContext"]
    assert not run("PreToolUse")
    for args in [(95, 10), (100, 10), (5, 100), (0, 0, False), (0, 0, True, -120)]:
        tick(*args)
        for event in ("PreToolUse", "PreModelRequest", "UserPromptSubmit"):
            assert run(event)["continue"] is False
            assert not run(event, "other-thread")
    tick(0, 0)
    assert not run("PreModelRequest")
    assert not run("PreToolUse", "other-thread")
    tick(11, 1)
    msg = run("PreToolUse")["hookSpecificOutput"]["additionalContext"]
    assert "Quota restored" in msg and "89%" in msg
    assert not run("UserPromptSubmit")
    tick(12, 100)
    tick(0, 100)
    assert run("UserPromptSubmit")["continue"] is False
    state, _ = update(state, {}, int(time.time()))
    tick(0, 0)
    assert (
        "Quota restored"
        in run("UserPromptSubmit")["hookSpecificOutput"]["additionalContext"]
    )
    assert not run("PreToolUse")
    tick(80, 20)
    state["windows"]["primary"]["reset"] = int(time.time()) - 1
    tick(0, 20)
    assert (
        "5-hour quota reset"
        in run("UserPromptSubmit")["hookSpecificOutput"]["additionalContext"]
    )
    assert not run("PreToolUse")
    print(
        "PASS delayed recovery, cross-thread exclusion, staggered resets, outage, one-time delivery"
    )
    print(
        "PASS isolated request and tool gates, unrelated sessions, warning deduplication, stale readings, recovery"
    )
