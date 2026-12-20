import json
import pathlib
import queue
import shutil
import subprocess as sp
import threading

BASE = pathlib.Path(__file__).resolve().parent


def cli():
    path = shutil.which("codex.exe")
    if path and "WindowsApps\\OpenAI.Codex_" in path:
        return path
    root = sp.check_output(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation",
        ],
        creationflags=sp.CREATE_NO_WINDOW,
        timeout=15,
        text=True,
    ).strip()
    if not root:
        raise RuntimeError("missing Codex")
    return str(pathlib.Path(root) / "app/resources/codex.exe")


class Meter:
    def __init__(self, env=None):
        self.p = sp.Popen(
            [cli(), "app-server"],
            cwd=BASE,
            env=env,
            stdin=-1,
            stdout=-1,
            stderr=sp.DEVNULL,
            creationflags=sp.CREATE_NO_WINDOW,
        )
        self.q = queue.Queue()
        threading.Thread(target=self.read, daemon=True).start()
        self.i = 0
        try:
            self.call(
                "initialize",
                dict(
                    clientInfo=dict(name="quota_guard", version="1.0"),
                    capabilities=dict(experimentalApi=True),
                ),
            )
            self.send(dict(method="initialized"))
        except Exception:
            self.close()
            raise

    def send(self, v):
        self.p.stdin.write(json.dumps(v).encode() + b"\n")
        self.p.stdin.flush()

    def read(self):
        try:
            for line in self.p.stdout:
                v = json.loads(line)
                if "id" in v and "method" not in v:
                    self.q.put(v)
        finally:
            self.q.put(None)

    def call(self, method, params):
        self.i += 1
        self.send(dict(method=method, id=self.i, params=params))
        v = self.q.get(timeout=30)
        if not v or v.get("id") != self.i or "error" in v:
            raise RuntimeError("RPC failed: " + method)
        return v["result"]

    def snapshot(self):
        r = self.call(
            "account/rateLimits/read",
            dict(excludeResetCreditDetails=True, supportsLunaReserve=False),
        )
        b = (r.get("rateLimitsByLimitId") or {}).get("codex") or r["rateLimits"]
        return dict(
            allowed=r.get("ordinaryUsageAllowed"),
            blocked=bool(b.get("spendControlReached") or b.get("rateLimitReachedType")),
            primary=b["primary"],
            secondary=b["secondary"],
        )

    def close(self):
        self.p.stdin.close()
        try:
            self.p.wait(timeout=3)
        except sp.TimeoutExpired:
            self.p.kill()


if __name__ == "__main__":
    m = Meter()
    try:
        print(m.snapshot())
    finally:
        m.close()
