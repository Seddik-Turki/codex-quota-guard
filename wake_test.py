import queue
import tempfile
import time
import uuid
from pathlib import Path
from unittest.mock import patch

from gate import gate
from guard import update
from wake import confirm_end, observe, THREAD, launch, read, ready, resume, write

turn = str(uuid.uuid4())
now = int(time.time())


def usage(left=90, weekly=85, ok=True):
    return dict(
        allowed=ok,
        blocked=False,
        primary=dict(
            usedPercent=100 - left, resetsAt=now + 600, windowDurationMins=300
        ),
        secondary=dict(
            usedPercent=100 - weekly, resetsAt=now + 86400, windowDurationMins=10080
        ),
    )


class Fake:
    def __init__(self):
        self.sent = 0
        self.last = turn
        self.status = "interrupted"
        self.allowed = True
        self.target = THREAD
        self.finished = queue.Queue()
        self.finished.put(("new", "completed"))

    def snapshot(self):
        return usage(ok=self.allowed)

    def call(self, method, p):
        if method == "hooks/list":
            return dict(
                data=[
                    dict(
                        hooks=[
                            dict(
                                enabled=True,
                                trustStatus="trusted",
                                eventName=k,
                                command=str(root / "gate.py"),
                            )
                            for k in [
                                "preModelRequest",
                                "preToolUse",
                                "userPromptSubmit",
                            ]
                        ]
                    )
                ]
            )
        assert p["threadId"] == THREAD
        if method == "thread/read":
            from wake import WORK
            return dict(thread=dict(id=THREAD, cwd=str(getattr(self, "cwd", WORK))))
        if method == "thread/goal/get":
            return dict(goal=getattr(self, "goal", None))
        if method == "thread/turns/list":
            return dict(data=[dict(id=self.last, status=self.status, completedAt=getattr(self, "end", now))])
        if method == "thread/resume":
            return dict(
                thread=dict(id=self.target, status=dict(type="idle")),
                modelProvider="openai",
            )
        assert method == "turn/start"
        self.sent += 1
        return dict(turn=dict(id="new"))


with tempfile.TemporaryDirectory() as folder, patch("wake.sp.Popen") as start:
    root = Path(folder) / THREAD
    root.mkdir()
    write(root / 'policy.json', dict(reserve=5, priority=0))
    write(root / "install.json", dict(command=str(root / "gate.py")))
    state = root / "status.json"
    pending = root / "pending.json"

    def event(kind, id=THREAD):
        return gate(dict(session_id=id, turn_id=turn, hook_event_name=kind), root)

    s, _ = update({}, usage(), now)
    write(state, s)
    event("PreModelRequest")
    low = usage(4)
    low["primary"]["resetsAt"] = now + 2
    lowstate, _ = update(s, low, now)
    write(state, lowstate)
    assert not event("PreToolUse", "other-session") and not pending.exists()
    assert event("PreToolUse")["continue"] is False and pending.exists()
    ticket = read(pending)
    assert not ready(ticket, lowstate, now)
    assert not ready(ticket, update(lowstate, usage(), now + 1)[0], now + 1)
    assert not ready(ticket, update(lowstate, usage(100, 2), now + 3)[0], now + 3)
    assert not ready(ticket, update(lowstate, usage(ok=False), now + 3)[0], now + 3)
    recovered, _ = update(lowstate, usage(), now + 3)
    with patch("time.time", return_value=now + 4):
        write(state, recovered)
        from wake import run_exclusive
        live = Fake()
        for end in (None, False, 0, now + 90):
            live.end = end
            confirm_end(live, recovered, root)
            launch(recovered, root)
            resume(live, root, ticket)
            assert pending.exists() and not start.called and not live.sent
        live.end = now + 2
        confirm_end(live, recovered, root)
        assert recovered["endedTurn"] == turn
        write(state, recovered)
        start.side_effect = lambda *a, **kw: run_exclusive(root, turn, lambda _: None)
        launch(recovered, root)
        launch(recovered, root)
        assert start.call_count == 1 and not pending.exists()
        assert start.call_args.args[0][-1] == turn
        from wake import defer_unsent
        denied = Fake()
        denied.allowed = False
        assert resume(denied, root, ticket) == "waiting for confirmed quota"
        assert not denied.sent
        (root / ("attempt-" + turn + ".txt")).touch()
        defer_unsent(root, turn, ticket)
        assert read(pending) == ticket
        run_exclusive(root, turn, lambda _: None)
        assert not pending.exists()
        fake = Fake()
        fake.goal = dict(threadId=THREAD, status="active", createdAt=now+1)
        resume(fake, root, ticket)
        assert not fake.sent
        for k, v in [
            ("allowed", False),
            ("cwd", "different"),
            ("last", "different"),
            ("target", "different"),
            ("status", "completed"),
            ("status", "inProgress"),
        ]:
            fake = Fake()
            setattr(fake, k, v)
            resume(fake, root, ticket)
            assert not fake.sent
        fake = Fake()
        assert resume(fake, root, ticket) == "completed" and fake.sent == 1
        write(pending, ticket)
        event("UserPromptSubmit")
        assert not pending.exists()
        fake = Fake()
        event("PreModelRequest")
        (root / "disable-wake").touch()
        resume(fake, root, ticket)
        assert not fake.sent
print(
    "PASS simulated guard stop, confirmed reset, staggered limits, fresh denial, exact thread, one launch, completed/new turns, cancellation, opt-out"
)

with tempfile.TemporaryDirectory() as folder, patch("wake.sp.Popen") as start:
    root = Path(folder) / THREAD
    root.mkdir()
    write(root / 'policy.json', dict(reserve=5, priority=0))
    write(root / "install.json", dict(command=str(root / "gate.py")))
    pending = root / "pending.json"
    marker = root / "progress-turn.txt"

    def action(kind, prompt="", tid=turn, session=THREAD):
        return gate(
            dict(session_id=session, turn_id=tid, hook_event_name=kind, prompt=prompt),
            root,
        )

    def sample(s):
        write(root / "status.json", s)

    sample(s)
    action("PreModelRequest")
    sample(lowstate)
    fake = Fake()
    fake.status = "completed"
    observe(fake, lowstate, root)
    assert not pending.exists()
    fake.goal = dict(threadId=THREAD, status="active", createdAt=now - 100)
    observe(fake, lowstate, root)
    ticket = read(pending)
    assert ticket["goal"] == now - 100
    with patch("time.time", return_value=now + 4):
        sample(recovered)
        for bad in ("paused", "complete", "blocked", "budgetLimited"):
            fake.goal["status"] = bad
            resume(fake, root, ticket)
            assert not fake.sent
        fake.goal["status"] = "active"
        fake.goal["createdAt"] += 1
        resume(fake, root, ticket)
        assert not fake.sent
        fake.goal["createdAt"] -= 1
        assert resume(fake, root, ticket) == "completed" and fake.sent == 1
    fake.goal["status"] = "paused"
    observe(fake, lowstate, root)
    assert not pending.exists()
    sample(lowstate)
    assert not action("UserPromptSubmit", "$quota-stop", session="different")
    assert not (root / "disable-wake").exists()
    assert action("UserPromptSubmit", "$quota-stop")["continue"] is False
    assert (root / "disable-wake").exists()
    assert action("UserPromptSubmit", "$quota-once check status")["continue"] is False
    assert action("UserPromptSubmit", "$quota-start")["continue"] is False
    assert not (root / "disable-wake").exists()
    write(root / "override.json", dict(bound=turn, start=now))
    assert action("UserPromptSubmit", "$quota-once")["continue"] is False
    for kind in ("UserPromptSubmit", "PreModelRequest", "PreToolUse"):
        assert action(kind)["continue"] is False
    assert not pending.exists() and not start.called
print(
    "PASS early checkpoint, manual pause, closed/replaced goals, controls, credit overrides rejected"
)


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder) / THREAD
    root.mkdir()
    write(root / 'policy.json', dict(reserve=5, priority=0))
    write(root / "install.json", dict(command=str(root / "gate.py")))
    sample(s)
    action("PreModelRequest")
    sample(lowstate)
    fake = Fake()
    fake.goal = dict(threadId=THREAD, status="active", createdAt=now - 100)
    observe(fake, lowstate, root)
    later = str(uuid.uuid4())
    assert action("PreModelRequest", tid=later)["continue"] is False
    shifted = read(root / "pending.json")
    assert shifted["turn"] == later and shifted["goal"] == fake.goal["createdAt"]
    fake.last = later
    fake.status = "completed"
    with patch("time.time", return_value=now + 4):
        sample(recovered)
        assert resume(fake, root, shifted) == "completed" and fake.sent == 1
    sample(lowstate)
    action("UserPromptSubmit", "new instruction", tid=str(uuid.uuid4()))
    action("PreModelRequest", tid=str(uuid.uuid4()))
    assert not (root / "pending.json").exists()
print("PASS active goal handoff without a new user prompt, manual replacement")

# Two projects recover together. Exercise Windows byte-range locking across processes.
import subprocess
import sys
from guard import policy, decision

with tempfile.TemporaryDirectory() as folder:
    first = Path(folder) / str(uuid.uuid4())
    second = Path(folder) / str(uuid.uuid4())
    now = int(time.time())
    for project, priority in [(first, 20), (second, 1)]:
        project.mkdir()
        write(project / "install.json", {})
        assert policy(project)[0] == 100
        write(project / "policy.json", dict(reserve=15, priority=priority))
        assert policy(project) == (15, priority)
        write(project / "pending.json", dict(thread=project.name, turn=turn,
              at=now-5, sequence=0, due={"primary":now-1}))
        state = update({}, usage(), now)[0]
        state.update(thread=project.name, reserve=15, endedTurn=turn, recovery=dict(sequence=1, at=now))
        write(project / "status.json", state)
        assert decision(state, now, project.name, 15)
        state["windows"]["secondary"]["left"] = 15
        assert not decision(state, now, project.name, 15)
    calls = []
    first_status = read(first / "status.json")
    from wake import claim_next
    write(first / "status.json", dict(first_status, endedTurn=None))
    with patch("wake.os.rename") as rename:
        assert not claim_next(first, turn, now)
        claim_next(second, turn, now)
        assert rename.call_count == 1 and rename.call_args.args[0].parent == second
    write(first / "status.json", first_status)
    run_exclusive(second, turn, calls.append)
    assert not calls and (second / "pending.json").exists()

    def competing_process(uid):
        calls.append(uid)
        subprocess.run([sys.executable, "-c",
            "from wake import run_exclusive; from pathlib import Path; import sys; "
            "run_exclusive(Path(sys.argv[1]),sys.argv[2],lambda _:sys.exit(9))",
            str(second), uid], cwd=Path(__file__).parent, check=True, timeout=10)
        assert (second / "pending.json").exists()

    run_exclusive(first, turn, competing_process)
    run_exclusive(first, turn, calls.append)
    assert calls == [turn]
    run_exclusive(second, turn, calls.append)
    assert calls == [turn, turn] and not (second / "pending.json").exists()
print("PASS priority, cross-process exclusion, retained queue, custom reserve and missing policy")

# A running monitor and a good sample alone do not prove hook coverage.
import os
from guard import diagnose

with tempfile.TemporaryDirectory() as folder:
    root = Path(folder) / THREAD
    root.mkdir()
    (root / "gate.py").touch()
    write(root / "install.json", dict(command=str(root / "gate.py")))
    fake = Fake()
    checks, valid = diagnose(fake, root, time.time())
    assert not valid
    for event in ("UserPromptSubmit", "PreToolUse", "PreModelRequest"):
        (root / (event + ".seen")).touch()
    assert diagnose(fake, root, time.time())[1]
    assert not diagnose(fake, root, time.time() + 301)[1]
    later = time.time() + 302
    for event in ("PreModelRequest", "PreToolUse"):
        os.utime(root / (event + ".seen"), (later, later))
    assert diagnose(fake, root, later)[1]
    for event in ("PreModelRequest", "PreToolUse"):
        os.utime(root / (event + ".seen"), None)
    os.utime(root / "gate.py", (time.time()+1, time.time()+1))
    assert not diagnose(fake, root, time.time())[1]
    os.utime(root / "gate.py", (1, 1))
    call = fake.call
    for bad in ("modified", "disabled", "duplicate", "wrong command"):
        def changed(method, params):
            data = call(method, params)
            if method == "hooks/list":
                hooks = data["data"][0]["hooks"]
                if bad == "modified":
                    hooks[0]["trustStatus"] = "modified"
                elif bad == "disabled":
                    hooks[0]["enabled"] = False
                elif bad == "duplicate":
                    hooks.append(hooks[0])
                else:
                    hooks[0]["command"] += ".other"
            return data
        fake.call = changed
        assert not diagnose(fake, root, time.time())[1]
print("PASS diagnostic requires exact trusted commands and fresh post-install activity")

# Reproduce a desktop turn that posts a final summary 39 seconds after a hook stop.
from control import command
from wake import track, matches
with tempfile.TemporaryDirectory() as folder:
    root = Path(folder) / THREAD
    root.mkdir()
    now = int(time.time())
    write(root / "install.json", dict(command=str(root / "gate.py")))
    sample(s)
    action("PreModelRequest")
    assert "Future" in command(root, "checkpoints")
    sample(lowstate)
    assert action("PreToolUse")["continue"] is False
    ticket = read(root / "pending.json")
    assert ticket["hookCheckpoint"] is True
    fake = Fake()
    fake.status = "completed"
    fake.end = ticket["at"] + 39
    sample(recovered)
    with patch("time.time", return_value=now + 45):
        assert resume(fake, root, ticket) == "completed" and fake.sent == 1
        assert not matches(fake, dict(ticket, at=fake.end+1), root)
        assert not matches(fake, dict(ticket, at=fake.end-181), root)
        assert not matches(fake, dict(ticket, hookCheckpoint=False), root)
        fake.goal = dict(threadId=THREAD, status="complete", createdAt=now-60)
        assert not matches(fake, ticket, root)
        fake.goal = None
        action("UserPromptSubmit","changed plans")
        resume(fake, root, ticket)
        assert fake.sent == 1
        track(root, "PreModelRequest", turn, s, True, now)
        track(root, "PreModelRequest", turn, lowstate, False, now, observed=True)
        assert not read(root / "pending.json")["hookCheckpoint"]
        command(root, "stop")
        command(root, "start")
        assert not matches(fake, ticket, root)
print("PASS opted-in hook checkpoint, ordinary completion, changed prompt and cancellation")

# The summary can predate the first low poll, and a refill can move a reset
# forward before the formerly advertised deadline (including a weekly reset).
from wake import ARMED, arm

with tempfile.TemporaryDirectory() as folder, patch("wake.sp.Popen") as start:
    root = Path(folder) / THREAD
    root.mkdir()
    write(root / "policy.json", dict(reserve=5, priority=0))
    write(root / "install.json", dict(command=str(root / "gate.py")))
    fake = Fake()
    fake.status = "completed"
    fake.end = now + 2
    low = update(s, usage(4, 0), now + 4)[0]
    replacement = usage(93, 100)
    reset = now + 61
    replacement["primary"]["resetsAt"] = reset + 300 * 60
    replacement["secondary"]["resetsAt"] = reset + 10080 * 60
    unknown = update(low, {}, now + 20)[0]
    full = update(unknown, replacement, reset)[0]
    pending = root / "pending.json"
    with patch("time.time", return_value=now + 1):
        arm(fake, root)
        observe(fake, s, root)
        assert not pending.exists()
    with patch("time.time", return_value=now + 5):
        sample(low)
        observe(fake, low, root)
        assert not pending.exists()  # Armed while live, then finished before cutoff.
        fake.end = now + 6
        assert not arm(fake, root, checkpoint=True)  # Mark the next summary while still running.
    low = dict(low, checked=now + 6)
    with patch("time.time", return_value=now + 7):
        observe(fake, low, root)
        ticket = read(pending)
        assert ticket["arm"] and set(ticket["due"]) == {"primary", "secondary"}
        assert not ready(ticket, low, now + 7)
    with patch("time.time", return_value=reset + 1):
        assert not ready(ticket, unknown, reset + 1)
        assert not ready(ticket, update(low, usage(93, 5), reset)[0], reset + 1)
        assert not ready(ticket, dict(full, recovery=dict(full["recovery"], restored=False)), reset + 1)
        assert not ready(ticket, full, reset + 81)
        assert ready(ticket, full, reset + 1)
        sample(full)
        fake.snapshot = lambda: replacement
        for bad in ("inProgress", "interrupted"):
            fake.status, fake.end = bad, None
            confirm_end(fake, full, root)
            launch(full, root)
            assert not start.called
        fake.status, fake.end = "completed", now + 6
        fake.goal = dict(threadId=THREAD, status="complete", createdAt=now - 100)
        assert not matches(fake, ticket, root)
        fake.goal = None
        fake.last = "different"
        assert not matches(fake, ticket, root)
        fake.last = turn
        fake.allowed = False
        fake.snapshot = lambda: usage(ok=False)
        assert resume(fake, root, ticket) == "waiting for confirmed quota"
        assert not fake.sent
        fake.snapshot = lambda: replacement
        confirm_end(fake, full, root)
        sample(full)
        start.side_effect = lambda *a, **kw: run_exclusive(
            root, turn, lambda _: resume(fake, root, ticket)
        )
        launch(full, root)
        launch(full, root)
        assert start.call_count == fake.sent == 1 and not pending.exists()
        action("UserPromptSubmit", "new instruction")
        assert not (root / ARMED).exists() and not matches(fake, ticket, root)
    (root / ("claimed-" + turn + ".json")).unlink()
    fake.goal = dict(threadId=THREAD, status="active", createdAt=now - 100)
    with patch("time.time", return_value=now + 1):
        arm(fake, root)
    with patch("time.time", return_value=now + 7):
        observe(fake, low, root)
        ticket = read(pending)
        fake.goal["status"] = "paused"
        observe(fake, low, root)
        fake.goal["status"] = "active"
        assert not matches(fake, ticket, root)
        command(root, "stop")
        assert not (root / ARMED).exists() and not pending.exists()
print("PASS unfinished handoff checkpoint, both windows, one-shot, in-flight turn, new prompt and pause")

with tempfile.TemporaryDirectory() as folder, patch("wake.os.startfile") as navigate:
    root = Path(folder) / THREAD
    root.mkdir()
    write(root / "install.json", dict(command=str(root / "gate.py")))
    command(root, "stop")
    command(root, "desktop")
    assert (root / "disable-wake").exists()
    command(root, "start")
    track(root, "PreModelRequest", turn, s, True, now)
    track(root, "PreToolUse", turn, lowstate, False, now)
    ticket = read(root / "pending.json")
    fake = Fake()
    call = fake.call
    host_status = "active"

    def desktop_call(method, params):
        assert method not in ("thread/resume", "turn/start")
        response = call(method, params)
        if method == "thread/read":
            response["thread"]["status"] = dict(type=host_status)
        return response

    fake.call = desktop_call
    with patch("time.time", return_value=now + 10):
        sample(recovered)
        assert resume(fake, root, ticket) == "session unavailable"
        host_status = "notLoaded"
        fake.allowed = False
        assert resume(fake, root, ticket) == "waiting for confirmed quota"
        fake.allowed = True
        sample(dict(recovered, checked=now - 100))
        resume(fake, root, ticket)
        navigate.assert_not_called()
        sample(recovered)
        assert "Desktop handoff" in resume(fake, root, ticket)
        navigate.assert_called_once_with("codex://threads/" + THREAD)
        action("UserPromptSubmit", "new prompt")
        resume(fake, root, ticket)
        assert navigate.call_count == 1 and fake.sent == 0
        command(root, "background")
        assert not (root / "desktop-handoff").exists()
print("PASS Desktop handoff without thread ownership, preserved pause, active chat, stale quota and cancellation")

with tempfile.TemporaryDirectory() as folder, patch("time.time", return_value=now + 10):
    root = Path(folder) / THREAD
    root.mkdir()
    write(root / "install.json", dict(command=str(root / "gate.py")))
    sample(recovered)
    track(root, "PreModelRequest", turn, s, True, now)
    track(root, "PreToolUse", turn, lowstate, False, now)
    assert "No active" in command(root, "takeover")
    fake = Fake()
    call = fake.call
    interrupts = []

    def interrupt_call(method, params):
        if method == "turn/interrupt":
            interrupts.append(params)
            return {}
        return call(method, params)

    def poll(timeout):
        if not interrupts:
            assert "Requested" in command(root, "takeover")
            raise queue.Empty
        return ("new", "interrupted")

    fake.call = interrupt_call
    fake.finished.get = poll
    assert resume(fake, root, read(root / "pending.json")) == "interrupted"
    assert interrupts == [dict(threadId=THREAD, turnId="new")]
    assert not (root / "takeover.json").exists() and not (root / "disable-wake").exists()
print("PASS takeover interrupts only the worker's own turn and preserves future recovery")

from wake import accept_delivery

for scenario in ("success", "busy", "cancel", "timeout", "stale", "new input"):
    with tempfile.TemporaryDirectory() as folder, patch("time.time", return_value=now + 10), \
            patch("wake.os.startfile") as navigate, patch("wake.time.sleep"):
        root = Path(folder) / THREAD
        root.mkdir()
        write(root / "install.json", dict(command=str(root / "gate.py")))
        command(root, "queue")
        sample(recovered)
        track(root, "PreModelRequest", turn, s, True, now)
        track(root, "PreToolUse", turn, lowstate, False, now)
        ticket = read(root / "pending.json")
        fake = Fake()
        call = fake.call
        queued = []
        removed = []

        def queue_call(method, params):
            assert method not in ("thread/resume", "turn/start", "thread/queue/start")
            if method == "thread/queue/list":
                if scenario == "busy":
                    return dict(data=[dict(id="other")])
                if not queued:
                    return dict(data=[])
                prompt = queued[0]
                if scenario == "success":
                    reply = action("UserPromptSubmit", prompt)
                    assert "Resume only the unfinished task" in reply["hookSpecificOutput"]["additionalContext"]
                    assert not accept_delivery(root, prompt)
                    fake.last = "native"
                    fake.status = "completed"
                    return dict(data=[])
                if scenario == "cancel":
                    command(root, "stop")
                elif scenario == "new input":
                    action("UserPromptSubmit", "new plan")
                elif scenario == "stale":
                    sample(dict(recovered, checked=now - 100))
                return dict(data=[dict(id="ours")])
            if method == "thread/queue/add":
                queued.append(params["input"][0]["text"])
                assert queued == ["New Quota available"]
                return dict(queuedSubmission=dict(id="ours", clientUserMessageId=params["clientUserMessageId"]))
            if method == "thread/queue/delete":
                removed.append(params["queuedSubmissionId"])
                return {}
            response = call(method, params)
            if method == "thread/read":
                response["thread"].update(modelProvider="openai", status=dict(type="notLoaded"))
            return response

        fake.call = queue_call
        with patch("wake.time.monotonic", side_effect=[0, 16, 91]):
            result = resume(fake, root, ticket)
        if scenario == "busy":
            assert not queued and not removed
        elif scenario == "success":
            assert result == "completed" and len(queued) == 1 and not removed
        else:
            assert removed == ["ours"] and not accept_delivery(root, queued[0])
        assert navigate.call_count == int(scenario == "timeout")
print("PASS native Desktop queue, no ownership transfer, replay, busy chat, stop, timeout, stale usage and new input")
