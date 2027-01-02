"""Per-thread operator controls, with no quota bypass."""
import sys
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent


def command(root, action):
    if action == "takeover":
        from wake import read, write

        result = read(root / "wake-result.json")
        if result.get("status") != "started" or not result.get("turn"):
            return "No active Guard recovery to interrupt."
        write(root / "takeover.json", dict(turn=result["turn"]))
        return "Requested release of the recovery turn. Retry in Desktop once it stops."
    if action in ("desktop", "background", "queue"):
        mode = root / "desktop-handoff"
        native = root / "native-queue"
        if action == "queue":
            native.touch()
            mode.unlink(missing_ok=True)
            return "Automatic recovery uses the original chat's Desktop queue. The current pause setting is preserved."
        native.unlink(missing_ok=True)
        if action == "desktop":
            mode.touch()
            return "Future recoveries will open the chat in Desktop for you to continue. The current pause setting is preserved."
        mode.unlink(missing_ok=True)
        return "Future recoveries can run in a separate worker that holds the chat. The current pause setting is preserved."
    if action in ("arm", "checkpoint"):
        from meter import Meter
        from wake import arm

        m = Meter()
        try:
            durable = arm(m, root, checkpoint=action == "checkpoint")
        finally:
            m.close()
        if action == "arm" and not durable:
            return (
                "Armed while the turn is running. This arm expires if the turn ends before the quota cutoff. "
                "If you are about to leave an unfinished handoff at the quota reserve, run control.py checkpoint instead."
            )
        return "Marked the turn unfinished for one continuation after confirmed quota cutoff and recovery."
    if action == "checkpoints":
        if (root / "disable-wake").exists():
            return "Auto-resume is off. Enable it before opting into quota checkpoints."
        (root / "allow-hook-checkpoints").touch()
        return "Future hook-stopped quota checkpoints can resume without an active goal."
    if action == "stop":
        (root / "disable-wake").touch()
        (root / "allow-hook-checkpoints").unlink(missing_ok=True)
    for name in ("pending.json", "progress-turn.txt", "override.json", "armed-recovery.json", "delivery.json"):
        (root / name).unlink(missing_ok=True)
    if action == "stop":
        return "Pending work cancelled. Auto-resume off. Quota checks remain on."
    if action == "start":
        (root / "disable-wake").unlink(missing_ok=True)
        if (root / "desktop-handoff").exists():
            return "Desktop handoff enabled for future quota stops. Send a message in the recovered chat to continue."
        return "Auto-resume enabled for future quota stops."
    raise ValueError(action)


def operator(root, kind, prompt):
    if kind != "UserPromptSubmit" or not isinstance(prompt, str):
        return None, None
    from wake import RECOVERY_TEXT, accept_delivery

    if prompt == RECOVERY_TEXT:
        context = accept_delivery(root, prompt)
        return (None, context) if context else ("This automatic recovery has expired or was cancelled.", None)
    if prompt.startswith("[Quota Guard recovery "):
        return "This automatic recovery has expired or was cancelled.", None
    (root / "delivery.json").unlink(missing_ok=True)
    text = prompt.strip().lower()
    if text in ("$quota-stop", "$quota-start", "$quota-checkpoints"):
        return command(root, text[7:]), None
    if text.split(maxsplit=1)[:1] == ["$quota-once"]:
        return "Credit overrides are disabled. Wait for confirmed recovery.", None
    return None, None


if __name__ == "__main__":
    if (len(sys.argv) != 2 or sys.argv[1] not in ("stop", "start", "checkpoints", "arm", "checkpoint", "desktop", "background", "queue", "takeover")
            or not (BASE / "gate.py").is_file() or str(uuid.UUID(BASE.name)) != BASE.name):
        raise SystemExit("Run installed control.py with stop, start, checkpoints, arm, checkpoint, desktop, background, queue or takeover.")
    try:
        print(command(BASE, sys.argv[1]))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
