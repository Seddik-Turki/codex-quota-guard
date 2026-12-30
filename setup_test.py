"""Exercise installation without touching Codex, hooks or Task Scheduler on the host."""

import json
import tempfile
import uuid
from pathlib import Path

from setup_guard import EVENTS, MODULES, configure

with tempfile.TemporaryDirectory() as temp:
    work = Path(temp) / "example workspace"
    work.mkdir()
    root = work / str(uuid.uuid4())
    file = work / "hooks.json"
    other = {
        "hooks": {
            "PreToolUse": [{"hooks": [{"type": "command", "command": "echo existing"}]}]
        },
        "extra": True,
    }
    file.write_text(json.dumps(other))
    configure(root, file, work)
    assert (root / "disable-wake").exists()
    assert all((root / f).is_file() for f in MODULES)
    import os
    os.utime(root / "gate.py", (100, 100))
    configure(root, file, work, resume=True, reserve=15, priority=25)
    assert (root / "gate.py").stat().st_mtime == 100
    assert json.loads((root / "policy.json").read_bytes()) == dict(reserve=15, priority=25)
    assert not (root / "disable-wake").exists()
    hooks = json.loads(file.read_bytes())["hooks"]
    for event in EVENTS:
        assert sum("gate.py" in str(h) for h in hooks[event]) == 1
    configure(root, file, work, remove=True)
    assert json.loads(file.read_bytes()) == other
    assert (root / "disable-wake").exists()
print("PASS isolated install, merge, reinstall, auto-resume opt-in and uninstall")
