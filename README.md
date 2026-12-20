# Codex Quota Guard

A Windows monitor for a single Codex conversation. Get a desktop notification at each 10% remaining, pause near the limit, and optionally resume an interrupted task when included usage returns.

**This is a best-effort guard.** It cannot cap spending, undo an in-flight request, or terminate a tool already running. Monitoring uses the signed-in Codex app server without sending model prompts. Automatic continuation starts a real model turn and can incur charges.

[Install](#install-on-windows) · [Session controls](#control-the-protected-session) · [Agent reproduction guide](Agent.md)

## What happens during a run

| Condition | Action |
| --- | --- |
| Either window crosses 90%, 80%, â€¦, 0% remaining | Show a desktop popup and record the crossing. A later hook can relay the latest status to the agent. |
| Either window has 5% or less left, or included use is blocked | Request a stop at the next supported hook. |
| A reading is missing, inconsistent, or older than 80 seconds | Request a stop. An outage by itself does not schedule a wake-up. |
| Included usage returns | Show a recovery notice and save it for the next prompt or tool hook. |
| Automatic resume is enabled and a quota interruption qualifies | Attempt one continuation in the same thread and workspace. |

Usage is shared across the account. Codex registers the three commands at user scope. Each checks the session ID before applying the guard. Other conversations can affect the numbers but are outside the cutoff.

## Install on Windows

Use a signed-in Windows Codex desktop installation with app-server support, Python 3.10+ with Tk and pythonw.exe, PowerShell and Task Scheduler. No third-party Python packages are required. The implementation expects the Codex 300-minute and 10,080-minute windows and the experimental app-server protocol. Versions and plans can differ.

1. Clone the repository and open PowerShell in the checkout. Run the offline checks below.
2. Get the UUID from the target chat by asking its agent to run `$env:CODEX_THREAD_ID`. In a separate terminal, provide that UUID explicitly. Set the workspace to the actual project directory where resumed work belongs.
3. Run the installer as your normal Windows user. It merges entries into `$CODEX_HOME/hooks.json` or `~/.codex/hooks.json`, copies the runtime to a per-thread folder and registers a limited logon task. Review local scripts before trusting them.

```powershell
$id = Read-Host 'Target Codex thread UUID'
$work = Read-Host 'Absolute project directory'
.\setup.ps1 -ThreadId $id -Workspace $work -AutoResume
```

Omit `-AutoResume` for alerts and stop checks only. To update, rerun with the same thread, Python interpreter, workspace and desired switch. The installer refuses to overwrite an unmanaged installation. Keep the same Codex home and signed-in account for the desktop and scheduled task.

4. Review the three entries pointing to the installed `gate.py` in Codex's hook review screen or `/hooks`. Trust only the expected commands. Fully quit the desktop app, reopen it and return to the target chat.
5. Send a message in that chat and ask for a harmless tool check. Verify current timestamps from PowerShell.

```powershell
$dir = Join-Path $env:LOCALAPPDATA "CodexQuotaGuard\$id"
Get-ScheduledTask -TaskName "CodexQuotaGuard-$id"
python "$dir\guard.py"
Get-ChildItem -LiteralPath $dir -Filter '*.seen' | Select-Object Name, LastWriteTime
```

Expect a running task, a recent reading, and fresh markers for UserPromptSubmit, PreModelRequest and PreToolUse. A running task alone does not prove hooks are executing. If readings are unavailable, run `python meter.py` from the checkout to diagnose Codex access. Recheck after Windows, Codex or Python updates. The task starts at interactive logon, retries failures and runs on battery. It cannot operate while the PC is off or asleep.

## Automatic continuation

The monitor polls approximately every 45 seconds, or 12 seconds near the cutoff. It does not use a model heartbeat. The guard queues a ticket if work hits the reserve or limit at a model or tool hook. For an active goal the monitor also checks for a matching turn seen in the last two minutes when the cutoff arrives. This covers an agent that saves a checkpoint and ends its turn before another hook runs. A completed checkpoint must have ended within 60 seconds before the cutoff sample or later. A subsequent automatic turn for the same goal can inherit that ticket. A new user prompt cancels the pending ticket. A reset by itself cannot start work.

After recovery the worker checks the last saved turn ID, interrupted or failed status (or a completed checkpoint under the same still-active goal), trusted hooks, an idle resumed thread, the OpenAI provider and a fresh included-usage reading. It sends the fixed continuation prompt in [wake.py](wake.py) and leaves approvals to a human. A claim is recorded before launch to prevent duplicate requests across restarts. Ambiguous failures require manual review. The desktop may need to reopen the conversation to display a continuation. A race with another client is possible.

## Control the protected session

Use these exact prompt prefixes in the protected chat. They are local hook commands. The desktop must deliver the prompt to UserPromptSubmit.

| Input | Effect |
| --- | --- |
| `$quota-stop` | Cancel pending recovery and local overrides and disable future wake-ups. The reserve still applies. |
| `$quota-start` | Re-enable future wake-ups. Does not revive cancelled work. |
| `$quota-once Summarize progress` | Let this one request through the local guard, including its tools, for up to 15 minutes. Paid usage is possible. |
| `$quota-once` alone | Arm the next submitted prompt for 90 seconds. |

Standalone controls end the submission locally. Codex may show the confirmation as a hook stop. If the desktop cannot submit a command, run `python "$dir\control.py" stop`, `start` or `once` in PowerShell using the installed directory above. Use the desktop Stop button for in-flight work. Manual goal pauses, completion and cancellation take precedence over automatic recovery. A local override cannot lift a provider block, change billing or guarantee a spending cap.

## Pause, debug or uninstall

- To disable automatic wake-ups, create `disable-wake` in the installation directory. Remove `pending.json` there to cancel an unclaimed ticket. A running turn needs to be stopped separately in Codex.
- Inspect `status.json`, `notices.log` and, after a wake attempt, `wake-result.json`. These files and turn IDs belong on your machine. The monitor does not save hook payloads or authentication tokens.
- To uninstall, run `.\setup.ps1 -ThreadId $id -Uninstall` from the checkout, then fully restart Codex. The installer removes its matching hook entries and task. It retains the per-thread folder for diagnostics. Stopping only the monitor leaves stale readings that can block the protected chat.

## Offline checks

```powershell
python setup_test.py
python check.py
python round_test.py
python wake_test.py
```

Run in an interactive Windows desktop with assertions enabled. Tests use temporary folders and simulated readings. They cover setup and removal, popup construction, cutoff, recovery, session isolation and duplicate prevention. They do not exhaust live quota or verify a billable production resume. See [Agent.md](Agent.md) for a reproduction checklist.
