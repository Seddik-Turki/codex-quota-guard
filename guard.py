import datetime
from pathlib import Path
import json
import msvcrt
import os
import subprocess as sp
import sys
import time

from meter import BASE, Meter

STATE = BASE / "status.json"
THREAD = BASE.name


def policy(root=BASE):
    try:
        config = json.loads((root / "policy.json").read_bytes())
        reserve, priority = config["reserve"], config["priority"]
        if (type(reserve) is int and 5 <= reserve <= 99
                and type(priority) is int and 0 <= priority <= 100):
            return reserve, priority
    except FileNotFoundError:
        if not (root / "install.json").exists():
            return 5, 0
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return 100, 0  # Invalid installation blocks all requests.


RESERVE, PRIORITY = policy()
WINDOWS = {"primary": (300, "5-hour"), "secondary": (10080, "Weekly")}


def save(path, v):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(v, indent=2), encoding="utf8")
    os.replace(temp, path)


def load():
    try:
        return json.loads(STATE.read_bytes())
    except Exception:
        return {}


def stamp(t):
    return datetime.datetime.fromtimestamp(t).strftime("%a %d %b %H:%M")


def update(prev, r, now):
    if not isinstance(prev, dict):
        prev = {}
    events = []
    waiting = prev.get("waitingForQuota", False) or prev.get("mode") in (
        "reserve",
        "limit",
    )
    resets = []
    old = prev.get("windows", {})
    if not isinstance(old, dict) or not all(isinstance(v, dict) and "left" in v
                                            and "reset" in v and "local" in v for v in old.values()):
        old = {}
    data = dict(thread=THREAD, checked=now, mode="unknown", windows=old, reserve=RESERVE, priority=PRIORITY)
    try:
        if type(r.get("allowed")) is not bool or type(r.get("blocked")) is not bool:
            raise ValueError()
        wins = {}
        for k, (mins, label) in WINDOWS.items():
            w = r[k]
            pct = w["usedPercent"]
            reset = w["resetsAt"]
            if not (
                w["windowDurationMins"] == mins
                and type(pct) in (int, float)
                and 0 <= pct <= 100
                and type(reset) is int
            ):
                raise ValueError()
            left = 100 - pct
            if reset <= now and left > 0 and pct > 0:
                raise ValueError()
            wins[k] = dict(left=left, reset=reset, local=stamp(reset))
        data["windows"] = wins
        for k, (_, label) in WINDOWS.items():
            current = wins[k]
            left = current["left"]
            p = old.get(k)
            if not p:
                continue
            start = p["left"]
            if current["reset"] > p["reset"] and now >= p["reset"] and left > start:
                resets.append(label)
                events.append(f"{label} window reset. {left}% left.")
                start = 100
            for mark in range(90, -1, -10):
                if left <= mark < start:
                    events.append(f"{label} usage reached {mark}% remaining.")
        least = min(w["left"] for w in wins.values())
        data["mode"] = (
            "limit"
            if r["blocked"] or not r["allowed"] or least <= 0
            else "reserve"
            if least <= RESERVE
            else "open"
        )
    except Exception:
        pass
    if data["mode"] == "open" and not decision(data, now):
        data["mode"] = "unknown"
    mode = data["mode"]
    data["waitingForQuota"] = mode in ("limit", "reserve") or (
        waiting and mode != "open"
    )
    data["recovery"] = prev.get("recovery")
    if mode == "open" and (waiting or resets):
        data["recovery"] = dict(
            at=now,
            sequence=(prev.get("recovery") or {}).get("sequence", 0) + 1,
            windows=resets,
            restored=waiting,
        )
        if waiting:
            events.append("Quota restored. Both windows permit included usage again.")
    if mode != prev.get("mode"):
        if mode == "unknown":
            events.append(
                "Usage unavailable. Guard requests a pause until a fresh reading."
            )
        if mode == "limit":
            events.append("Included usage blocked. Wait for confirmed recovery.")
        if mode == "reserve":
            events.append(f"{RESERVE}% safety margin reached. Guard requests a pause.")
        if mode == "open" and not waiting:
            events.append(
                "Included usage confirmed. Work can continue."
                if prev
                else "Quota monitor started."
            )
    return data, events


def decision(state, now, thread=THREAD, reserve=RESERVE):
    try:
        return (
            state["thread"] == thread
            and state.get("reserve", 5) == reserve
            and type(state["checked"]) in (int, float)
            and 0 <= now - state["checked"] <= 80
            and state["mode"] == "open"
            and all(
                reserve < state["windows"][k]["left"] <= 100
                and type(state["windows"][k]["reset"]) is int
                and state["windows"][k]["reset"] > now
                for k in WINDOWS
            )
        )
    except Exception:
        return False


def summary(state):
    return "     ".join(
        label + " " + str(state["windows"][k]["left"]) + "% left until " + state["windows"][k]["local"]
        for k, (_, label) in WINDOWS.items()
        if k in state["windows"]
    )


def popup(text, test=False):
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    root.title("Codex Quota Guard")
    root.configure(bg="#12232e")
    tk.Label(
        root,
        text="CODEX    /    QUOTA GUARD",
        font=("Segoe UI", 10, "bold"),
        bg="#12232e",
        fg="#8ee6ce",
    ).pack(anchor="w", padx=18, pady=(14, 6))
    tk.Label(
        root,
        text=text,
        font=("Segoe UI", 11),
        justify="left",
        wraplength=420,
        bg="#12232e",
        fg="white",
    ).pack(anchor="w", padx=18, pady=(0, 14))
    tk.Button(root, text="Dismiss", command=root.destroy).pack(
        anchor="e", padx=18, pady=(0, 14)
    )
    root.update_idletasks()
    root.geometry(
        "+%d+%d"
        % (
            max(0, root.winfo_screenwidth() - root.winfo_reqwidth() - 38),
            max(0, root.winfo_screenheight() - root.winfo_reqheight() - 100),
        )
    )
    if test:
        root.destroy()
        return
    root.attributes("-topmost", True)
    root.deiconify()
    root.after(45000, root.destroy)
    root.mainloop()


def alert(state, events):
    text = "\n".join(events) + "\n\n" + summary(state)
    with (BASE / "notices.log").open("a", encoding="utf8") as f:
        f.write(stamp(time.time()) + "  " + text.replace("\n", " ") + "\n")
    sp.Popen(
        [sys.executable, str(BASE / "guard.py"), "popup", text],
        cwd=BASE,
        creationflags=sp.CREATE_NO_WINDOW,
    )


def monitor():
    lock = open(BASE / "running.lock", "a+b")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return
    m = None
    while True:
        prev = load()
        r = {}
        try:
            if not m:
                m = Meter()
            r = m.snapshot()
        except Exception:
            if m:
                try:
                    m.close()
                except Exception:
                    pass
            m = None
        state, events = update(prev, r, int(time.time()))
        state["resumeEnabled"] = not (BASE / "disable-wake").exists()
        save(STATE, state)
        if events:
            alert(state, events)
        try:
            from wake import confirm_end, launch, observe

            observe(m, state)
            confirm_end(m, state)
            if state.get("endedTurn"):
                save(STATE, state)
                launch(state)
        except Exception as exc:
            save(
                BASE / "wake-result.json",
                dict(
                    at=int(time.time()), status="launch failed: " + type(exc).__name__
                ),
            )
        left = min([w["left"] for w in state["windows"].values()] or [100])
        time.sleep(12 if state["mode"] == "open" and left <= RESERVE + 10 else 45)


def diagnose(m, root, now):
    """Report evidence from the host and recent real hook invocations."""
    from wake import WORK, hook_states

    thread = m.call("thread/read", dict(threadId=THREAD, includeTurns=False))["thread"]
    same = thread["id"] == THREAD and Path(thread["cwd"]) == WORK and WORK.is_dir()
    checks = {"Workspace": "matches" if same else "changed"}
    installed = (root / "gate.py").stat().st_mtime
    valid = same
    for event, status in hook_states(m, root).items():
        try:
            seen = (root / (event + ".seen")).stat().st_mtime
            observed = installed <= seen <= now
            recent = observed and now - seen <= 300
        except OSError:
            observed = recent = False
        detail = "seen recently" if recent else (
            "seen since installation" if observed else "no post-install invocation")
        checks[event] = f"{status}, {detail}"
        # A long turn gets no additional user submissions while it runs.
        valid = valid and status == "trusted" and (
            observed if event == "UserPromptSubmit" else recent)
    return checks, valid


def doctor():
    try:
        import uuid

        if str(uuid.UUID(THREAD)) != THREAD:
            raise ValueError()
        m = Meter()
        try:
            checks, valid = diagnose(m, BASE, time.time())
        finally:
            m.close()
        for label, detail in checks.items():
            print(f"{label}: {detail}")
        if not valid:
            print("Protection unverified. Review /hooks, restart Codex and run a harmless tool in this chat.")
            return 1
        print("Trusted hooks observed. Check Task Scheduler separately.")
        return 0 if decision(load(), time.time()) else 1
    except Exception as exc:
        print("Protection unverified. Run installed guard.py doctor and check Codex access.", type(exc).__name__)
        return 1


if __name__ == "__main__":
    if sys.argv[1:] and sys.argv[1] == "popup":
        popup(sys.argv[2])
    elif sys.argv[1:] == ["monitor"]:
        monitor()
    else:
        state = load()
        print("Quota OPEN" if decision(state, time.time()) else "Quota STOP", summary(state))
        wake = "off" if (BASE / "disable-wake").exists() else (
            "queued" if (BASE / "pending.json").exists() else "armed")
        checkpoints = "on" if (BASE / "allow-hook-checkpoints").is_file() else "off"
        print(f"Reserve {RESERVE}% | Priority {PRIORITY} | Auto-resume {wake} | Hook checkpoints {checkpoints}")
        if sys.argv[1:] == ["doctor"]:
            sys.exit(doctor())
        print("Use guard.py doctor to check hook trust and recent activity.")
