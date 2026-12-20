"""Per-thread operator controls. Only inspect command prefixes on submitted prompts."""

import json
import os
import sys
import time
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent


def save(path, data):
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def command(root, action, now):
    for name in ("pending.json", "progress-turn.txt", "override.json"):
        (root / name).unlink(missing_ok=True)
    if action == "stop":
        (root / "disable-wake").touch()
        return "Automatic wake-ups stopped. Pending work and overrides cancelled. Quota checks remain on."
    if action == "start":
        (root / "disable-wake").unlink(missing_ok=True)
        return "Automatic wake-ups enabled for future quota stops."
    if action == "once":
        save(root / "override.json", dict(armed=now))
        return "Next request within 90 seconds can use paid credits. One turn, at most 15 minutes."
    raise ValueError(action)


def operator(root, kind, turn, prompt, now):
    path = root / "override.json"
    if kind == "UserPromptSubmit":
        words = prompt.strip().split(maxsplit=1) if isinstance(prompt, str) else []
        if words in (["$quota-stop"], ["$quota-start"]):
            return command(root, words[0][7:], now)
        if words == ["$quota-once"]:
            return command(root, "once", now)
        if len(words) == 2 and words[0] == "$quota-once":
            command(root, "once", now)
        elif path.exists() and json.loads(path.read_bytes()).get("submitted"):
            path.unlink(missing_ok=True)
    if not path.exists():
        return False
    data = json.loads(path.read_bytes())
    if "bound" not in data:
        if not 0 <= now - data["armed"] <= 90:
            path.unlink(missing_ok=True)
            return False
        if kind == "UserPromptSubmit":
            data["submitted"] = True
            if turn:
                data.update(bound=str(uuid.UUID(str(turn))), start=now)
            save(path, data)
            return True
        if not data.get("submitted") or kind != "PreModelRequest":
            return False
        data.update(bound=str(uuid.UUID(str(turn))), start=now)
        save(path, data)
    return (
        kind in ("PreModelRequest", "PreToolUse")
        and data["bound"] == turn
        and 0 <= now - data["start"] < 900
    )


if __name__ == "__main__":
    if (
        len(sys.argv) != 2
        or sys.argv[1] not in ("once", "stop", "start")
        or not (BASE / "gate.py").is_file()
    ):
        raise SystemExit("Run installed control.py with once, stop or start.")
    if str(uuid.UUID(BASE.name)) != BASE.name:
        raise SystemExit("Use the installed copy.")
    print(command(BASE, sys.argv[1], time.time()))
