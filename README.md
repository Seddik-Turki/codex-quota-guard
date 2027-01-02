# Codex Quota Guard

Protect a Windows Codex conversation with a reserve on both five-hour and weekly usage. Get a popup every 10% remaining. Optionally continue interrupted work when included usage returns.

**This cannot guarantee zero charges.** An in-flight request, delayed usage, another client or an untrusted hook can cross the reserve. Monitoring reads the signed-in Codex app server without model prompts. A continuation starts a real turn. Keep paid fallback off at the account level. The guard does not change billing or allow credit overrides.

## Install on Windows

Use signed-in Codex Desktop, Python 3.10+ with Tk and pythonw.exe, PowerShell and Task Scheduler. Run the [offline checks](#offline-checks) first. In the target chat, ask the agent to run this from the checkout with the actual project directory.

```powershell
$id = $env:CODEX_THREAD_ID
$work = Read-Host 'Absolute project directory'
.\setup.ps1 -ThreadId $id -Workspace $work -AutoResume -Reserve 5 -Priority 0
```

Omit `-AutoResume` for monitoring and stop checks only. In a separate terminal set `$id` to the target conversation UUID. Repeat for each conversation. Reinstall with the same Python, workspace and Codex home and all desired options to update.

Review the three installed `gate.py` commands in Codex `/hooks`, then fully quit and reopen the app. Send a message and run a harmless tool in the protected chat. Check for a running task, a current reading and fresh markers for UserPromptSubmit, PreModelRequest and PreToolUse.

```powershell
$dir = Join-Path $env:LOCALAPPDATA "CodexQuotaGuard\$id"
Get-ScheduledTask -TaskName "CodexQuotaGuard-$id"
python "$dir\guard.py" doctor
```

Run `doctor` within five minutes of the tool check. It checks the workspace, trusted commands, a prompt since hook installation and recent model and tool activity. Exit code zero also requires an open quota reading.

## Control the protected session

- Run `python "$dir\control.py" queue` to let Desktop execute automatic recoveries in the original chat. Guard adds one message to the native Codex queue and leaves the conversation interactive. Keep Desktop signed in. If the message is still waiting after 15 seconds, Guard opens the original chat in Desktop. After 90 seconds it withdraws an unclaimed message. This mode requires support for `thread/queue/add`, `list` and `delete`. A queue failure stops the attempt without launching a separate owner.
- While Desktop shows “This is open in another app” during a background recovery, run `python "$dir\control.py" takeover` to interrupt that specific recovery turn. This can leave work unfinished. Click **Retry** when the worker exits. Future automatic recoveries stay enabled.
- Run `python "$dir\control.py" desktop` for a Desktop handoff. After an eligible recovery, Guard opens the original chat through its Codex link. Send a message there to continue. Guard never takes ownership of the conversation in this mode. Run `python "$dir\control.py" background` to restore automatic execution in a separate worker. Desktop can show “This is open in another app” until that worker exits. Switching modes preserves a manual pause. Use `$quota-start` to enable future recoveries.
- When stopping near the quota reserve with authorized work still unfinished, run `python "$dir\control.py" checkpoint` before posting your handoff. The checkpoint survives the summary and allows one continuation after a confirmed cutoff and recovery. Use `arm` after an already-posted unfinished summary or while a turn is still executing. A running turn without a goal loses a plain arm if it ends before the cutoff. A new prompt, a different turn or an observed goal pause, replacement or completion cancels either one.
- Optional `$quota-checkpoints` or `python "$dir\control.py" checkpoints` allows a continuation without an active goal if a quota hook blocked an ongoing turn and Codex recorded it as completed within three minutes. A final summary can look like finished work. This option can start one unnecessary turn if the task actually finished. Leave it off to exclude those completions.
- `$quota-stop` clears checkpoint consent, cancels pending work and disables auto-resume. Quota protection stays on. Use Codex Stop for running work.
- `$quota-start` enables future recoveries. PowerShell equivalents are `python "$dir\control.py" stop` and `python "$dir\control.py" start`.
- Uninstall with `.\setup.ps1 -ThreadId $id -Uninstall` and restart Codex. Local diagnostics remain. Stopping only the monitor leaves stale readings that block requests.

## Recovery and multiple projects

A hook requests a stop when either window reaches the reserve (5–99%), included usage is blocked or the sample is unknown or older than 80 seconds. The monitor polls every 45 seconds, or 12 near the cutoff. An outage alone never queues work. Keep Windows awake and signed in.

A recorded quota interruption or a confirmed cutoff for an explicitly armed turn can queue a continuation. The worker checks actual recovery, the original thread, workspace, goal, hook trust and fresh usage. A new prompt cancels the queue. Paused, blocked, replaced and completed goals are ineligible. A fresh quota denial before sending can requeue. Ambiguous attempts require manual review.

Updated installations under the same Windows profile serialize automatic turns. Among ready tickets, higher priority (0–100) wins, then the oldest ticket. A running worker keeps its place. Manual sessions, other devices and scheduled jobs are outside this lock. Disable overlapping automations. A scheduled prompt could use quota before it can run a meter check.

Inspect `status.json`, `notices.log` and `wake-result.json` locally. See [Agent.md](Agent.md) for troubleshooting and verification.

## Offline checks

```powershell
python setup_test.py
python check.py
python round_test.py
python wake_test.py
```

Run in an interactive Windows desktop with assertions enabled. Tests simulate quota and model calls.
