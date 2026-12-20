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
        override = operator(root, kind, turn, event.get("prompt", ""), time.time())
    except (ValueError, KeyError, OSError, TypeError):
        override = False
    del event
    if isinstance(override, str):
        return {"continue": False, "stopReason": override}
    if override:
        if kind == "UserPromptSubmit":
            return {
                "hookSpecificOutput": {
                    "hookEventName": kind,
                    "additionalContext": "The user explicitly allowed this one request through the local quota guard. Only perform the attached request. Do not change billing or resume other work.",
                }
            }
        return None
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
            "stopReason": "Codex quota guard paused this session. Included usage is low, blocked or unconfirmed. Wait for recovery or use $quota-once followed by your request to allow possible paid usage.",
        }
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
                return {
                    "hookSpecificOutput": {
                        "hookEventName": kind,
                        "additionalContext": "Codex quota monitor. "
                        + notice
                        + summary(state)
                        + ". Stop before paid usage. Check the guard before long runs.",
                    }
                }
        except OSError:
            pass
    return None


if __name__ == "__main__":
    result = gate(json.load(sys.stdin.buffer))
    if result:
        print(json.dumps(result))
