"""Per-thread operator controls, with no quota bypass."""
import sys
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent


def command(root, action):
    if action == "checkpoints":
        if (root / "disable-wake").exists():
            return "Auto-resume is off. Enable it before opting into quota checkpoints."
        (root / "allow-hook-checkpoints").touch()
        return "Future hook-stopped quota checkpoints can resume without an active goal."
    if action == "stop":
        (root / "disable-wake").touch()
        (root / "allow-hook-checkpoints").unlink(missing_ok=True)
    for name in ("pending.json", "progress-turn.txt", "override.json"):
        (root / name).unlink(missing_ok=True)
    if action == "stop":
        return "Pending work cancelled. Auto-resume off. Quota checks remain on."
    if action == "start":
        (root / "disable-wake").unlink(missing_ok=True)
        return "Auto-resume enabled for future quota stops."
    raise ValueError(action)


def operator(root, kind, prompt):
    if kind != "UserPromptSubmit" or not isinstance(prompt, str):
        return None
    text = prompt.strip().lower()
    if text in ("$quota-stop", "$quota-start", "$quota-checkpoints"):
        return command(root, text[7:])
    if text.split(maxsplit=1)[:1] == ["$quota-once"]:
        return "Credit overrides are disabled. Wait for confirmed recovery."
    return None


if __name__ == "__main__":
    if (len(sys.argv) != 2 or sys.argv[1] not in ("stop", "start", "checkpoints")
            or not (BASE / "gate.py").is_file() or str(uuid.UUID(BASE.name)) != BASE.name):
        raise SystemExit("Run installed control.py with stop, start or checkpoints.")
    print(command(BASE, sys.argv[1]))
