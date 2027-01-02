"""Use only routing fields. Never persist hook payloads."""

import json
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent


def gate(event, root=BASE):
    if event.get("session_id", event.get("thread_id")) != BASE.name:
        return None
    kind = event.get("hook_event_name", "")
    turn = event.get("turn_id")
    from control import operator

    try:
        message, recovery_context = operator(root, kind, event.get("prompt"))
    except OSError:
        message, recovery_context = "Quota control failed. Check the installed directory.", None
    del event
    if message:
        return {"continue": False, "stopReason": message}
    from guard import decision, summary

    try:
        state = json.loads((root / "status.json").read_bytes())
    except Exception:
        state = {}
    now = time.time()
    go = decision(state, now)
    try:
        if kind in ("PreModelRequest", "PreToolUse", "UserPromptSubmit"):
            (root / (kind + ".seen")).write_text(str(int(now)), encoding="ascii")
    except OSError:
        pass
    try:
        from wake import track

        track(root, kind, turn, state, go, now)
    except Exception:
        pass
    if not go:
        return {
            "continue": False,
            "stopReason": "Codex quota guard paused this session. Included usage is low, blocked or unconfirmed. Wait for confirmed recovery.",
        }
    context = [recovery_context] if recovery_context else []
    if kind in ("UserPromptSubmit", "PreToolUse", "PostToolUse"):
        try:
            prev = root / "delivered.txt"
            log = root / "notices.log"
            stamp = str(log.stat().st_mtime_ns) if log.exists() else "0"
            recovery = state.get("recovery")
            ack = root / "recovery-delivered.txt"
            notice = ""
            if recovery and (
                not ack.exists()
                or ack.read_text() != str(recovery.get("sequence", recovery["at"]))
            ):
                labels = ", ".join(
                    x for x in ("5-hour", "Weekly") if x in recovery["windows"]
                )
                if labels:
                    notice = labels + " quota reset. "
                if recovery["restored"]:
                    notice += "Quota restored. "
                notice += "Included usage confirmed again for this session. "
            if notice or not prev.exists() or prev.read_text() != stamp:
                prev.write_text(stamp)
                if notice:
                    ack.write_text(str(recovery.get("sequence", recovery["at"])))
                context.append(
                    "Codex quota monitor. " + notice + summary(state)
                    + ". Stop before paid usage. Check the guard before long runs."
                )
                if (root / "native-queue").is_file() and any(
                    window["left"] <= state["reserve"] + 5
                    for window in state["windows"].values()
                ):
                    context.append(
                        f"If authorized work remains and you are ending this turn to preserve quota, "
                        f'run python "{root / "control.py"}" checkpoint before posting the handoff.'
                    )
        except OSError:
            pass
    if context:
        return {"hookSpecificOutput": {
            "hookEventName": kind, "additionalContext": "\n".join(context)
        }}
    return None


if __name__ == "__main__":
    result = gate(json.load(sys.stdin.buffer))
    if result:
        print(json.dumps(result))
