import queue
import tempfile
import time
import uuid
from pathlib import Path
from unittest.mock import patch

from gate import gate
from guard import update
from wake import observe, THREAD, launch, read, ready, resume, write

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
        if method == "thread/goal/get":
            return dict(goal=getattr(self, "goal", None))
        if method == "thread/turns/list":
            return dict(data=[dict(id=self.last, status=self.status)])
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
        launch(recovered, root)
        launch(recovered, root)
        assert start.call_count == 1 and not pending.exists()
        assert start.call_args.args[0][-1] == turn
        for k, v in [
            ("allowed", False),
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
    assert action("UserPromptSubmit", "$quota-once check status")["hookSpecificOutput"]
    assert not action("PreModelRequest") and not action("PreToolUse")
    assert action("PreModelRequest", tid=str(uuid.uuid4()))["continue"] is False
    with patch("time.time", return_value=now + 999):
        assert action("PreModelRequest")["continue"] is False
    assert action("UserPromptSubmit", "explain $quota-once")["continue"] is False
    assert action("UserPromptSubmit", "$quota-start")["continue"] is False
    assert not (root / "disable-wake").exists()
    assert action("UserPromptSubmit", "$quota-once")["continue"] is False
    assert action("UserPromptSubmit", "one request", tid=None)["hookSpecificOutput"]
    assert not action("PreModelRequest")
    assert action("UserPromptSubmit", "next request")["continue"] is False
    assert not pending.exists() and not start.called
print(
    "PASS early checkpoint, manual pause, closed/replaced goals, controls, override isolation and expiry"
)


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder) / THREAD
    root.mkdir()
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
