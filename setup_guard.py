"""Stage a single-thread installation. Task Scheduler is managed by setup.ps1."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
EVENTS = ("PreModelRequest", "PreToolUse", "UserPromptSubmit")
MODULES = ("gate.py", "guard.py", "wake.py", "meter.py", "control.py")


def patch_hooks(path, command, remove=False):
    raw = path.read_bytes() if path.exists() else None
    data = json.loads(raw) if raw is not None else {}
    groups = data.setdefault("hooks", {})
    item = {"hooks": [{"type": "command", "command": command, "timeout": 10}]}
    for event in EVENTS:
        entries = groups.get(event, [])
        if not isinstance(entries, list):
            raise ValueError("Unsupported hook structure")
        if remove:
            entries = [e for e in entries if e != item]
        elif item not in entries:
            entries.append(item)
        if entries:
            groups[event] = entries
        else:
            groups.pop(event, None)
    if remove and raw is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
    )
    if (path.read_bytes() if path.exists() else None) != raw:
        raise RuntimeError("Concurrent hook edit. Retry after it finishes.")
    os.replace(tmp, path)


def configure(root, hooks, work, resume=False, remove=False, reserve=5, priority=0):
    manifest = root / "install.json"
    if remove:
        previous = json.loads(manifest.read_text(encoding="utf8"))
        if previous["hooks"] != str(hooks):
            raise ValueError("Restore the original CODEX_HOME before uninstalling.")
        patch_hooks(hooks, previous["command"], True)
        (root / "disable-wake").touch()
        (root / "allow-hook-checkpoints").unlink(missing_ok=True)
        (root / "pending.json").unlink(missing_ok=True)
        (root / "progress-turn.txt").unlink(missing_ok=True)
        return
    if root.exists() and not manifest.is_file():
        raise FileExistsError(
            "Unmanaged installation already exists. Refusing to overwrite."
        )
    if not 5 <= reserve <= 99 or not 0 <= priority <= 100:
        raise ValueError("Invalid reserve or priority")
    work = work.resolve(strict=True)
    if not work.is_dir():
        raise ValueError("Workspace must be a directory")
    command = subprocess.list2cmdline([sys.executable, str(root / "gate.py")])
    settings = dict(command=command, hooks=str(hooks), workspace=str(work))
    if (
        manifest.exists()
        and json.loads(manifest.read_text(encoding="utf8")) != settings
    ):
        raise ValueError(
            "Use the original Python, Codex home and workspace for this thread."
        )
    root.mkdir(parents=True, exist_ok=True)
    (root / "disable-wake").touch()
    manifest.write_text(json.dumps(settings), encoding="utf8")
    for name in MODULES:
        target = root / name
        if not target.is_file() or target.read_bytes() != (SOURCE / name).read_bytes():
            shutil.copyfile(SOURCE / name, target)
    (root / "workspace.txt").write_text(str(work), encoding="utf8")
    policy = root / "policy.json"
    temp = policy.with_suffix(".tmp")
    temp.write_text(json.dumps(dict(reserve=reserve, priority=priority)))
    os.replace(temp, policy)
    patch_hooks(hooks, command)
    (root / "override.json").unlink(missing_ok=True)
    if resume:
        (root / "disable-wake").unlink()
    else:
        (root / "allow-hook-checkpoints").unlink(missing_ok=True)
        (root / "pending.json").unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("thread", type=uuid.UUID)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--remove", action="store_true")
    parser.add_argument("--reserve", type=int, default=5)
    parser.add_argument("--priority", type=int, default=0)
    a = parser.parse_args()
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    configure(
        Path(os.environ["LOCALAPPDATA"]) / "CodexQuotaGuard" / str(a.thread),
        home / "hooks.json",
        a.workspace,
        a.resume,
        a.remove,
        a.reserve,
        a.priority,
    )
