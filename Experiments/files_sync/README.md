# Trying Files on two computers

Start with the [sync retrospective](../../Documentation/sync-retrospective.md) for the findings.
These demos create temporary computers on one machine and use local MinIO.
Run from the repository root with the project virtual environment installed and `minio` on your path.
The participant session and checks using `--ntfy` also need Docker running for local ntfy.
Use disposable edits and copy any observations before quitting.

## Try it yourself

```sh
.venv/bin/python Experiments/files_sync/files_watch_run.py
```

Run the two commands it prints in separate terminals and edit the folders it names.
Use `core` in the harness to exchange signing permissions and `quit` to clean up.
This quick run polls every five seconds and disables the occasional independent check.
The participant session uses the ordinary intervals.
For setup through the Manager and Files, follow [first use](files-first-use.md).
To watch someone decide when to leave, use the [facilitator script](files-lid-session.md) instead.

## Repeat a finding

- [Watch a folder](files-watch-results.md) through everyday edits, conflicts, interruptions and a key change.
- [Drop an announcement](files-missed-notifications.md) and see whether the receiver finds the last edit.
- [Trigger a warning](files-uploaded-warning.md) by withholding signing permission or a key.
- [Stop the sender at each step](files-handoff-demo.md) and [compare automatic and manual exchange](files-handoff-comparison.md).
  This earlier demo simulates the controls and messages.
- [Measure a round trip](ping_pong.py) between teammates using local ntfy in Docker.
- [Run the original folder prototype](files-auto-sync.md) to see how it handles concurrent edits.

The reports describe the code at the time of each run.
The current command includes the later warning and periodic checks.
