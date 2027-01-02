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
    "Follow the latest user instructions. "
    "Check existing progress before acting. Do not repeat completed actions, restart paused tasks, "
    "revive cancelled goals or work on other projects. If there is no unfinished authorized work, stop."
)
ARMED = "armed-recovery.json"
RECOVERY_TEXT = "New Quota available"


def prompt_revision(root):
    try:
        return (root / "UserPromptSubmit.seen").stat().st_mtime_ns
    except FileNotFoundError:
        return None


def read(path):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}


def write(path, obj):
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(obj))
    os.replace(tmp, path)


def track(root, kind, turn, state, go, now, *, observed=False):
    if root.name != THREAD or (root / "disable-wake").exists():
        return
    pending = root / "pending.json"
    if kind == "UserPromptSubmit":
        (root / ARMED).unlink(missing_ok=True)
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
    if read(root / ARMED).get("turn") == turn:
        return  # Only the monitor can record the cutoff for an explicitly armed turn.
    if state.get("thread") != THREAD or state.get("mode") not in ("reserve", "limit"):
        return
    if not 0 <= now - state["checked"] <= 80:
        return
    if not active.exists() or (root / ("claimed-" + turn + ".json")).exists():
        return
    if active.read_text() != turn:
        # A real prompt clears the pending ticket above. An automatic goal
        # continuation can reach its first model check without a new prompt.
        ticket = read(pending)
        if (
            kind == "PreModelRequest"
            and ticket.get("thread") == THREAD
            and ticket.get("goal") is not None
            and ticket.get("turn") == active.read_text()
        ):
            ticket["turn"] = turn
            active.write_text(turn)
            write(pending, ticket)
        return
    if pending.exists() and read(pending).get("turn") == turn:
        return
    wins = state["windows"]
    due = {k: w["reset"] for k, w in wins.items() if w["left"] <= state.get("reserve", 5)}
    write(
        pending,
        dict(
            thread=THREAD,
            turn=turn,
            at=int(now),
            hookCheckpoint=not observed and (root / "allow-hook-checkpoints").is_file(),
            due=due,
            sequence=(state.get("recovery") or {}).get("sequence", 0),
        ),
    )


def ready(ticket, state, now, thread=THREAD, **limits):
    from guard import WINDOWS, decision

    if not ticket or ticket.get("thread") != thread or not decision(state, now, thread, **limits):
        return False
    rec = state.get("recovery") or {}
    if rec.get("sequence", 0) <= ticket["sequence"] or rec["at"] < ticket["at"]:
        return False
    if "arm" in ticket and rec.get("restored") is not True:
        return False
    if not ticket["due"] and not (rec.get("restored") or rec.get("windows")):
        return False
    return all(
        state["windows"][k]["reset"] > old
        and (
            now >= old
            # The service can replace a window before its estimated reset.
            # Require the replacement window to have started since the cutoff.
            or ("arm" in ticket and ticket["at"] <=
                state["windows"][k]["reset"] - WINDOWS[k][0] * 60 <= rec["at"])
        )
        for k, old in ticket["due"].items()
    )


def has_ended(row, now):
    # A second app-server can label a live desktop turn interrupted with no end time.
    end = row.get("completedAt")
    return (row.get("status") in ("interrupted", "failed", "completed")
            and type(end) is int and 0 < end <= now)


def confirm_end(m, state, root=BASE):
    """Only advertise a ready ticket to other projects after observing its end."""
    state.pop("endedTurn", None)
    if not m or (root / "disable-wake").exists():
        return
    ticket = read(root / "pending.json")
    if not ready(ticket, state, time.time()):
        return
    if matches(m, ticket, root):
        state["endedTurn"] = ticket["turn"]


def launch(state, root=BASE):
    pending = root / "pending.json"
    if root.name != THREAD or not pending.exists() or (root / "disable-wake").exists():
        return
    ticket = read(pending)
    if not ready(ticket, state, time.time()):
        return
    turn = str(uuid.UUID(ticket["turn"]))
    claim = root / ("claimed-" + turn + ".json")
    if claim.exists() or state.get("endedTurn") != turn:
        return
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


def goal_info(m):
    # Keep the goal body out of local state and logs.
    g = m.call("thread/goal/get", dict(threadId=THREAD))["goal"]
    if g is None:
        return None
    if g["threadId"] != THREAD:
        raise ValueError("wrong goal thread")
    return (g["status"], g["createdAt"])


def arm(m, root, *, checkpoint=False):
    """Explicitly authorize one future recovery for the current turn."""
    if (root / "disable-wake").exists() or (root / "pending.json").exists():
        raise ValueError("Auto-resume must be enabled with no queued recovery.")
    revision = prompt_revision(root)
    original = m.call("thread/read", dict(threadId=THREAD, includeTurns=False))["thread"]
    if original["id"] != THREAD or Path(original["cwd"]) != WORK or not WORK.is_dir():
        raise ValueError("Configured thread or workspace changed.")
    if any(value != "trusted" for value in hook_states(m, root).values()):
        raise ValueError("The three quota hooks must be trusted.")
    row = latest(m)
    turn = str(uuid.UUID(row["id"]))
    goal = goal_info(m)
    if goal and goal[0] not in ("active", "usageLimited"):
        raise ValueError("The goal is paused, blocked or closed.")
    if revision != prompt_revision(root) or latest(m).get("id") != turn:
        raise ValueError("The conversation changed while arming.")
    if (root / ("claimed-" + turn + ".json")).exists():
        raise ValueError("This turn already has a recovery claim.")
    ended = has_ended(row, time.time())
    write(root / ARMED, dict(
        token=uuid.uuid4().hex, turn=turn, goal=goal[1] if goal else None,
        at=time.time(), prompt=revision, ended=ended, checkpoint=checkpoint,
    ))
    return ended or goal is not None


def armed_matches(m, root, armed, turn):
    if (armed.get("turn") != turn or armed["prompt"] != prompt_revision(root)
            or (root / "disable-wake").exists()
            or (root / ("cancelled-arm-" + armed["token"])).exists()):
        return False
    goal = goal_info(m)
    if goal is None:
        return armed["goal"] is None
    return goal[0] in ("active", "usageLimited") and goal[1] == armed["goal"]


def observe_armed(m, state, root, armed):
    pending = root / "pending.json"
    turn = armed["turn"]
    cancelled = root / ("cancelled-arm-" + armed["token"])
    if cancelled.exists() or (root / ("claimed-" + turn + ".json")).exists():
        return
    row = latest(m)
    if row.get("id") != turn or not armed_matches(m, root, armed, turn):
        cancelled.touch()
        return
    now = time.time()
    # A plain arm on a running turn can be followed by an ordinary completion.
    # A checkpoint explicitly marks the upcoming handoff as unfinished.
    if (not pending.exists() and armed["goal"] is None and not armed["ended"]
            and armed.get("checkpoint") is not True
            and has_ended(row, now) and row["completedAt"] <= state["checked"]):
        cancelled.touch()
        return
    if (pending.exists() or state["mode"] not in ("limit", "reserve")
            or state.get("thread") != THREAD
            or not max(now - 80, armed["at"]) <= state["checked"] <= now
            or read(root / ARMED) != armed):
        return
    write(pending, dict(
        thread=THREAD, turn=turn, arm=armed["token"], at=state["checked"],
        sequence=(state.get("recovery") or {}).get("sequence", 0),
        due={key: w["reset"] for key, w in state["windows"].items()
             if w["left"] <= state["reserve"]},
    ))


def observe(m, state, root=BASE):
    """Capture an active goal at cutoff even when no subsequent hook runs."""
    if root.name != THREAD or (root / "disable-wake").exists() or not m:
        return
    pending = root / "pending.json"
    armed = read(root / ARMED)
    if armed:
        observe_armed(m, state, root, armed)
        return
    if state.get("mode") not in ("limit", "reserve"):
        return
    if pending.exists():
        ticket = read(pending)
        goal = goal_info(m)
        if (
            ticket.get("goal") is None
            and goal
            and goal[0] in ("active", "usageLimited")
        ):
            if goal[1] <= ticket["at"] and pending.exists():
                ticket["goal"] = goal[1]
                write(pending, ticket)
        if ticket.get("goal") is not None:
            if (
                not goal
                or goal[0] not in ("active", "usageLimited")
                or goal[1] != ticket["goal"]
            ):
                pending.unlink(missing_ok=True)
                (root / "progress-turn.txt").unlink(missing_ok=True)
                write(
                    root / "wake-result.json",
                    dict(at=state["checked"], status="goal paused, replaced or closed"),
                )
        return
    marker = root / "progress-turn.txt"
    if (
        not marker.exists()
        or not -2 <= state["checked"] - marker.stat().st_mtime <= 120
    ):
        return
    turn = str(uuid.UUID(marker.read_text()))
    if (root / ("claimed-" + turn + ".json")).exists():
        return
    goal = goal_info(m)
    if not goal or goal[0] not in ("active", "usageLimited"):
        return
    row = latest(m)
    if row.get("id") != turn or row.get("status") not in (
        "inProgress",
        "completed",
        "interrupted",
        "failed",
    ):
        return
    if row.get("completedAt") and row["completedAt"] < state["checked"] - 60:
        return
    if (
        not marker.exists()
        or marker.read_text() != turn
        or (root / "disable-wake").exists()
    ):
        return
    track(root, "PreModelRequest", turn, state, False, time.time(), observed=True)
    ticket = read(pending)
    if ticket.get("turn") == turn:
        ticket["goal"] = goal[1]
        write(pending, ticket)
        write(
            root / "wake-result.json",
            dict(at=state["checked"], status="queued at quota cutoff"),
        )


def matches(m, ticket, root=BASE):
    row = latest(m)
    if row.get("id") != ticket["turn"] or not has_ended(row, time.time()):
        return False
    if "arm" in ticket:
        armed = read(root / ARMED)
        return armed.get("token") == ticket["arm"] and armed_matches(
            m, root, armed, row["id"]
        )
    goal = goal_info(m)
    if goal and goal[0] not in ("active", "usageLimited"):
        return False
    if goal and "goal" not in ticket:
        return False
    if "goal" in ticket:
        if not goal or goal[1] != ticket["goal"]:
            return False
        if row.get("status") == "completed":
            return True
    if row.get("status") == "completed" and goal is None:
        # A hook can stop the work even when Codex records a final summary
        # as a completed turn. A reset or a recent ordinary completion alone
        # must never start a new request.
        return (ticket.get("hookCheckpoint") is True
                and (root / "allow-hook-checkpoints").is_file()
                and 0 <= row["completedAt"] - ticket["at"] <= 180)
    return row.get("status") in ("interrupted", "failed")


def hook_states(m, root):
    hooks = m.call("hooks/list", dict(cwds=[str(WORK)]))["data"][0]["hooks"]
    expected = read(root / "install.json").get("command")
    result = {}
    for event in ("PreModelRequest", "PreToolUse", "UserPromptSubmit"):
        name = event[0].lower() + event[1:]
        matches = [h for h in hooks if h["eventName"] == name and expected
                   and h.get("command") == expected]
        if len(matches) != 1:
            result[event] = "duplicate" if matches else "missing"
        elif matches[0].get("enabled") is not True:
            result[event] = "disabled"
        else:
            result[event] = matches[0].get("trustStatus") or "unknown"
    return result


def accept_delivery(root, prompt):
    """Reject a delayed or replayed native submission at UserPromptSubmit."""
    path = root / "delivery.json"
    delivery = read(path)
    if not isinstance(delivery, dict) or not delivery.get("message"):
        return None
    now = time.time()
    if (prompt != RECOVERY_TEXT
            or not (root / "native-queue").is_file()
            or (root / "disable-wake").exists()
            or delivery.get("prompt") != prompt_revision(root)
            or not 0 <= now - delivery.get("at", 0) <= 120
            or not ready(delivery.get("ticket"), read(root / "status.json"), now)):
        return None
    path.unlink()
    return delivery["message"]


def queue_recovery(m, root, ticket, message, current):
    """Enqueue only. The Desktop owner drains the queue and runs the turn."""
    args = dict(threadId=THREAD)
    if m.call("thread/queue/list", args)["data"]:
        return "another message is queued"
    revision = prompt_revision(root)
    if not matches(m, ticket, root) or not current():
        return "eligibility changed"
    token = str(uuid.uuid4())
    path = root / "delivery.json"
    write(path, dict(at=time.time(), prompt=revision, ticket=ticket, message=message))
    result = m.call("thread/queue/add", dict(
        **args, clientUserMessageId=token,
        input=[dict(type="text", text=RECOVERY_TEXT, text_elements=[])],
    ))
    submission = result["queuedSubmission"]
    if submission["clientUserMessageId"] != token:
        raise RuntimeError("unexpected queue receipt")
    uid = submission["id"]
    write(root / "wake-result.json", dict(at=int(time.time()), status="queued in Desktop"))
    started = time.monotonic()
    opened = False
    while True:
        rows = m.call("thread/queue/list", args)["data"]
        if not any(row["id"] == uid for row in rows):
            break
        elapsed = time.monotonic() - started
        if (elapsed >= 90 or len(rows) != 1 or not current()
                or not matches(m, ticket, root) or revision != prompt_revision(root)):
            path.unlink(missing_ok=True)
            m.call("thread/queue/delete", dict(**args, queuedSubmissionId=uid))
            return "Desktop queue cancelled or timed out"
        if elapsed >= 15 and not opened:
            # A loaded chat polls its queue. Open an unloaded one in Desktop.
            os.startfile("codex://threads/" + THREAD)
            opened = True
        time.sleep(1)

    # Keep the cross-project lock through the owner's turn without resuming it.
    while True:
        row = latest(m)
        if row.get("id") != ticket["turn"]:
            break
        if time.monotonic() - started > 120:
            return "queue removed without a confirmed turn"
        time.sleep(1)
    turn = row["id"]
    write(root / "wake-result.json", dict(at=int(time.time()), status="Desktop turn observed", turn=turn))
    while row.get("id") == turn:
        if has_ended(row, time.time()):
            return row["status"]
        time.sleep(5)
        row = latest(m)
    return "Desktop moved to another turn"


def resume(m, root, ticket):
    from guard import update

    desktop = (root / "desktop-handoff").is_file()
    native = (root / "native-queue").is_file()

    def current():
        if ((root / "disable-wake").exists() or not WORK.is_dir()
                or desktop != (root / "desktop-handoff").is_file()
                or native != (root / "native-queue").is_file()):
            return False
        try:
            if "arm" in ticket:
                armed = read(root / ARMED)
                if (armed.get("token") != ticket["arm"]
                        or armed["prompt"] != prompt_revision(root)):
                    return False
            elif (root / "progress-turn.txt").read_text() != ticket["turn"]:
                return False
        except FileNotFoundError:
            return False
        return ready(ticket, read(root / "status.json"), time.time())

    if not current() or not matches(m, ticket, root):
        return "superseded or no interrupted turn"
    original = m.call("thread/read", dict(threadId=THREAD, includeTurns=False))["thread"]
    if original["id"] != THREAD or Path(original["cwd"]) != WORK:
        return "workspace changed"
    if any(value != "trusted" for value in hook_states(m, root).values()):
        return "guard unavailable"
    if native and original.get("modelProvider") != "openai":
        return "session unavailable"
    if desktop or native:
        if original.get("status", {}).get("type") not in ("idle", "notLoaded"):
            return "session unavailable"
    else:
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
    if not ready(ticket, fresh, now):
        return "waiting for confirmed quota"
    if not matches(m, ticket, root) or not current() or not ready(ticket, fresh, time.time()):
        return "eligibility changed"
    if desktop:
        # Only navigate. A second app-server resuming the thread locks Desktop.
        os.startfile("codex://threads/" + THREAD)
        return "Desktop handoff requested. Send a message in the chat to continue."
    task = ("explicitly marked for quota recovery" if "arm" in ticket
            else "that the quota guard interrupted")
    message = (f"Automatic quota recovery. Resume only the unfinished task "
               f"{task} in this conversation. {PROMPT}")
    if native:
        return queue_recovery(m, root, ticket, message, current)
    turn = m.call(
        "turn/start",
        dict(threadId=THREAD, input=[dict(
            type="text", text=message, text_elements=[],
        )]),
    )["turn"]
    write(
        root / "wake-result.json",
        dict(at=int(time.time()), status="started", turn=turn["id"]),
    )
    interrupted = False
    while True:
        try:
            e = m.finished.get(timeout=1)
        except queue.Empty:
            request = root / "takeover.json"
            if not interrupted and read(request).get("turn") == turn["id"]:
                m.call("turn/interrupt", dict(threadId=THREAD, turnId=turn["id"]))
                interrupted = True
                request.unlink(missing_ok=True)
            continue
        if not e:
            return "needs attention"
        if e[0] == turn["id"]:
            return e[1]


def claim_next(root, turn, now):
    """Called under the shared worker lock. Losing projects keep their tickets."""
    from guard import policy

    choices = []
    for folder in root.parent.iterdir():
        if folder != root and (not folder.is_dir() or not (folder / "install.json").is_file()):
            continue
        try:
            pending = folder / "pending.json"
            if not pending.is_file() or (folder / "disable-wake").exists():
                continue
            ticket = read(pending)
            uid = str(uuid.UUID(ticket["turn"]))
            if type(ticket["at"]) is not int or ticket["turn"] != uid:
                continue
            if (folder / ("claimed-" + uid + ".json")).exists():
                continue
            reserve, priority = policy(folder)
            state = read(folder / "status.json")
            if state.get("endedTurn") == uid and ready(ticket, state, now, folder.name, reserve=reserve):
                choices.append((-priority, ticket["at"], folder.name, uid))
        except (ValueError, KeyError, TypeError, OSError, AttributeError):
            continue
    if not choices or min(choices)[2:] != (root.name, turn):
        return False
    # On Windows rename cannot overwrite an existing claim.
    claim = root / ("claimed-" + turn + ".json")
    os.rename(root / "pending.json", claim)
    return read(claim).get("turn") == turn


def run_exclusive(root, turn, run):
    import msvcrt

    with (root.parent / "recovery.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        if claim_next(root, turn, time.time()):
            run(turn)


def main():
    if not (BASE / "workspace.txt").is_file() or str(uuid.UUID(THREAD)) != THREAD:
        return
    run_exclusive(BASE, str(uuid.UUID(sys.argv[1])), run_claim)


def defer_unsent(root, turn, ticket):
    """Only for an explicit pre-send denial. Never retry an ambiguous RPC."""
    if (root / "disable-wake").exists() or (root / "pending.json").exists():
        return
    if "arm" in ticket:
        armed = read(root / ARMED)
        if armed.get("token") != ticket["arm"] or armed["prompt"] != prompt_revision(root):
            return
    elif (root / "progress-turn.txt").read_text() != turn:
        return
    claim = root / ("claimed-" + turn + ".json")
    if read(claim) == ticket:
        (root / ("attempt-" + turn + ".txt")).unlink()
        os.rename(claim, root / "pending.json")


def run_claim(turn):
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
            if status == "waiting for confirmed quota":
                defer_unsent(BASE, turn, ticket)
        finally:
            m.close()
    except Exception as exc:
        status = "needs attention: " + type(exc).__name__
    write(BASE / "wake-result.json", dict(at=int(time.time()), status=status))
    from guard import alert, load

    alert(load(), ["Automatic continuation: " + status])


if __name__ == "__main__":
    main()
