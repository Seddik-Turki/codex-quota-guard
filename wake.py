"""Event-driven, one-shot continuation of a quota-interrupted Codex turn."""

import json
import os
import queue
import subprocess as sp
import sys
import time
import uuid
from pathlib import Path

from meter import BASE, Meter

THREAD = BASE.name
WORK = (
    Path((BASE / "workspace.txt").read_text(encoding="utf-8").strip())
    if (BASE / "workspace.txt").exists()
    else BASE
)
PROMPT = (
    "Automatic quota recovery. Resume only the unfinished task "
    "that the quota guard interrupted in this conversation. Follow the latest user instructions. "
    "Check existing progress before acting. Do not repeat completed actions, restart paused tasks, "
    "revive cancelled goals or work on other projects. If there is no unfinished authorized work, stop."
)


def read(path):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}


def write(path, obj):
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(obj))
    os.replace(tmp, path)


def track(root, kind, turn, state, go, now):
    if root.name != THREAD or (root / "disable-wake").exists():
        return
    pending = root / "pending.json"
    if kind == "UserPromptSubmit":
        pending.unlink(missing_ok=True)
        (root / "progress-turn.txt").unlink(missing_ok=True)
        return
    if kind not in ("PreModelRequest", "PreToolUse"):
        return
    try:
        turn = str(uuid.UUID(str(turn)))
    except ValueError:
        return
    active = root / "progress-turn.txt"
    if go:
        if pending.exists() and read(pending).get("turn") != turn:
            pending.unlink(missing_ok=True)
        active.write_text(turn)
        return
    if state.get("thread") != THREAD or state.get("mode") not in ("reserve", "limit"):
        return
    if not 0 <= now - state["checked"] <= 80:
        return
    if not active.exists() or active.read_text() != turn:
        return
    if (root / ("claimed-" + turn + ".json")).exists():
        return
    wins = state["windows"]
    due = {k: w["reset"] for k, w in wins.items() if w["left"] <= 5}
    write(
        pending,
        dict(
            thread=THREAD,
            turn=turn,
            at=int(now),
            due=due,
            sequence=(state.get("recovery") or {}).get("sequence", 0),
        ),
    )


def ready(ticket, state, now):
    from guard import decision

    if not ticket or ticket.get("thread") != THREAD or not decision(state, now):
        return False
    rec = state.get("recovery") or {}
    if rec.get("sequence", 0) <= ticket["sequence"] or rec["at"] < ticket["at"]:
        return False
    if not ticket["due"] and not (rec.get("restored") or rec.get("windows")):
        return False
    return all(
        now >= old and state["windows"][k]["reset"] > old
        for k, old in ticket["due"].items()
    )


def launch(state, root=BASE):
    pending = root / "pending.json"
    if root.name != THREAD or not pending.exists() or (root / "disable-wake").exists():
        return
    ticket = read(pending)
    if not ready(ticket, state, time.time()):
        return
    turn = str(uuid.UUID(ticket["turn"]))
    claim = root / ("claimed-" + turn + ".json")
    if claim.exists():
        return
    # Windows rename never replaces an existing claim. Claim before launch, never retry a possible send.
    os.rename(pending, claim)
    sp.Popen(
        [sys.executable, str(root / "wake.py"), turn],
        cwd=root,
        stdin=sp.DEVNULL,
        stdout=sp.DEVNULL,
        stderr=sp.DEVNULL,
        creationflags=sp.CREATE_NO_WINDOW,
    )


class Worker(Meter):
    def __init__(self):
        self.finished = queue.Queue()
        super().__init__()

    def read(self):
        try:
            for line in self.p.stdout:
                v = json.loads(line)
                if "id" in v:
                    if "method" in v:
                        # Do not grant unattended approvals or answer user questions.
                        self.finished.put(None)
                        return
                    self.q.put(v)
                elif (
                    v.get("method") == "turn/completed"
                    and v["params"]["threadId"] == THREAD
                ):
                    t = v["params"]["turn"]
                    self.finished.put((t["id"], t["status"]))
        finally:
            self.q.put(None)
            self.finished.put(None)


def latest(m):
    rows = m.call(
        "thread/turns/list", dict(threadId=THREAD, limit=1, itemsView="notLoaded")
    )["data"]
    return rows[0] if rows else {}


def matches(m, ticket):
    row = latest(m)
    return row.get("id") == ticket["turn"] and row.get("status") in (
        "interrupted",
        "failed",
    )


def resume(m, root, ticket):
    from guard import update

    def current():
        if (root / "disable-wake").exists() or not WORK.is_dir():
            return False
        if (root / "progress-turn.txt").read_text() != ticket["turn"]:
            return False
        return ready(ticket, read(root / "status.json"), time.time())

    if not current() or not matches(m, ticket):
        return "superseded or no interrupted turn"
    hooks = m.call("hooks/list", dict(cwds=[str(WORK)]))["data"][0]
    verified = {
        h["eventName"]
        for h in hooks["hooks"]
        if h["enabled"]
        and h["trustStatus"] == "trusted"
        and str(root / "gate.py") in h.get("command", "")
    }
    if not {"preModelRequest", "preToolUse", "userPromptSubmit"} <= verified:
        return "guard unavailable"
    info = m.call(
        "thread/resume", dict(threadId=THREAD, excludeTurns=True, cwd=str(WORK))
    )
    t = info["thread"]
    if (
        t["id"] != THREAD
        or t["status"]["type"] != "idle"
        or info["modelProvider"] != "openai"
    ):
        return "session unavailable"
    snapshot = m.snapshot()
    now = time.time()
    fresh, _ = update(read(root / "status.json"), snapshot, int(now))
    if not ready(ticket, fresh, now) or not current() or not matches(m, ticket):
        return "eligibility changed"
    turn = m.call(
        "turn/start",
        dict(threadId=THREAD, input=[dict(type="text", text=PROMPT, text_elements=[])]),
    )["turn"]
    write(
        root / "wake-result.json",
        dict(at=int(time.time()), status="started", turn=turn["id"]),
    )
    while True:
        e = m.finished.get()
        if not e:
            return "needs attention"
        if e[0] == turn["id"]:
            return e[1]


def main():
    if not (BASE / "workspace.txt").is_file() or str(uuid.UUID(THREAD)) != THREAD:
        return
    turn = str(uuid.UUID(sys.argv[1]))
    claim = BASE / ("claimed-" + turn + ".json")
    ticket = read(claim)
    if ticket.get("turn") != turn or ticket.get("thread") != THREAD:
        return
    status = "needs attention"
    try:
        with (BASE / ("attempt-" + turn + ".txt")).open("x") as f:
            f.write(str(int(time.time())))
    except FileExistsError:
        return
    try:
        m = Worker()
        try:
            status = resume(m, BASE, ticket)
        finally:
            m.close()
    except Exception as exc:
        status = "needs attention: " + type(exc).__name__
    write(BASE / "wake-result.json", dict(at=int(time.time()), status=status))
    from guard import alert, load

    alert(load(), ["Automatic continuation: " + status])


if __name__ == "__main__":
    main()
