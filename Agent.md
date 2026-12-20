# Reproduce Codex Quota Guard

Use this runbook when asked to reproduce the guard for another Windows conversation. Never reuse a thread ID or workspace from a previous installation.

## 1. Establish the target

In the target chat read `$env:CODEX_THREAD_ID` and confirm the intended project path. The checkout, project and runtime directory are distinct. Run the [README](README.md) offline checks before changing the machine. Do not use Python optimization flags. Check that `python meter.py` returns both windows and an explicit included-usage decision. Keep readings local.

## 2. Install and review

Use the README installer with the selected UUID and absolute workspace. Include `-AutoResume` only when unattended continuation is requested. If the installation already exists outside the installer, preserve it and avoid duplicate tasks. Never copy live hooks.json into the repo. Do not bypass trust prompts, change billing, grant unattended permissions or add security exclusions.

After hook review and an app restart, ask for one harmless command in the selected chat. Confirm the task runs, the reading is fresh and all three marker timestamps are newer than the restart. Confirm an unrelated synthetic ID returns no action using round_test.py. Do not interrupt unrelated conversations to test isolation.

## 3. Verify recovery without spending quota

- Run check.py for threshold crossings, reserve, deduplication and unknown usage.
- Run round_test.py for separate hook invocations, stale samples, delayed recovery and a second session.
- Run wake_test.py for one launch after recovery, cancellation, a changed thread, an in-progress or completed turn and denial of a fresh quota check.
- Run setup_test.py to verify a temporary installation preserves another hook across reinstall and uninstall.

Never fabricate a live status file. For a naturally occurring interruption, inspect pending.json locally, then look for one claim and a wake result after recovery. If an attempt is ambiguous, inspect the conversation before considering a manual retry. Never delete an attempt record to force a replay.

## 4. Report evidence

Distinguish offline simulations, live hook timestamps, scheduler restart, and an actual completed recovery. State which were verified and which were not. A fresh account reading cannot promise free usage. Include the stop and uninstall steps. Keep runtime state, full paths, account information, identifiers and project contents out of commits.
