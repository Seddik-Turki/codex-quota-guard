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
- Run wake_test.py for one launch after recovery, cancellation, a cooperative checkpoint, manual pause, refusal of credit overrides, a changed thread, an in-progress or completed turn and denial of a fresh quota check.
- The same test arms an explicitly unfinished summary, confirms a cutoff in both windows and accepts an early refill only after the service replaces those windows. It also checks that a turn finishing before the cutoff loses an arm set while it was running without a goal.
- Run setup_test.py to verify a temporary installation preserves another hook across reinstall and uninstall.

Never fabricate a live status file. For a naturally occurring interruption, inspect pending.json locally, then look for one claim and a wake result after recovery. If an attempt is ambiguous, inspect the conversation before considering a manual retry. Never delete an attempt record to force a replay.

## 4. Diagnose a missed wake-up

1. Check the task and reading timestamp first. A reset popup confirms account recovery only. A model turn requires an eligible ticket.
2. Check whether automatic resume is enabled and whether the same goal is active. A goal paused by its owner must stay paused. Never restart it to test the guard.
   For a one-shot arm, inspect `armed-recovery.json` locally. Use `control.py checkpoint` before posting an explicitly unfinished quota handoff. A plain arm on a running turn without a goal can expire if the summary comes before the monitor's first low reading. The confirmed cutoff must occur after the arm. New prompts and changed or closed goals invalidate it.
3. Check the timeline. The fallback watches for a matching turn with recent activity (120 seconds) and a checkpoint ending no more than 60 seconds before the sample. A subsequent automatic turn in the same goal can inherit its ticket. A new user prompt clears it.
4. After quota recovery, check for `endedTurn` in the current status. A second app-server can show an active desktop turn as interrupted with a missing completion time. The queue waits for a terminal status and a valid `completedAt` timestamp. If the host never supplies one, inspect the conversation and use `$quota-stop` before continuing manually.
5. Look for a claim, attempt record and wake-result.json. If the worker reports changed eligibility, check the latest turn, goal, workspace, hook trust and fresh usage before asking the operator how to proceed.
6. With `control.py queue`, verify the `native-queue` marker and an empty `thread/queue/list` before a recovery. The worker submits through `thread/queue/add` and observes the owner. A busy queue, manual pause, expired reading or replacement prompt prevents delivery. Never retry an ambiguous submission by taking ownership of the conversation.

## 5. Operator commands

Use `$quota-stop` to cancel pending work and disable wakes. Use `$quota-start` to enable future wakes. Quota checks stay enabled. See [session controls](README.md#control-the-protected-session).

## 6. Report evidence

Distinguish offline simulations, live hook timestamps, scheduler restart, and an actual completed recovery. State which were verified and which were not. A fresh account reading cannot promise free usage. Include the stop and uninstall steps. Keep runtime state, full paths, account information, identifiers and project contents out of commits.
