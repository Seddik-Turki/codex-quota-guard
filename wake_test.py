import queue
import tempfile
import time
import uuid
from pathlib import Path
from unittest.mock import patch

from gate import gate
from guard import update
from wake import THREAD, launch, read, ready, resume, write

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
