# 👀 Folder Watcher (always-on agent)

An agent with **no chat box**. It runs in the background and summarizes every file you drop into a folder.

```bash
pip install -r requirements.txt
python watcher.py                       # watches ./watched_inbox
python watcher.py --folder "C:\Users\you\Downloads"
python watcher.py --once                # process what's there, then exit (good for Task Scheduler / cron)
```
Each file gets `summaries/<name>.summary.md` (summary, key points, action-item checkboxes), and `summaries/DIGEST.md` collects a running one-line log.

## How it works
- **Event-driven**: `watchdog` fires `on_created` / `on_modified` when files appear.
- `wait_until_stable()` waits until the file has finished being written (important for large downloads).
- **Structured output** (`FileSummary` schema) gives consistent summaries every time.
- **Idempotent**: files that already have an up-to-date summary are skipped, so restarts are safe.
- **Never crashes on one bad file**: errors are logged and the watcher keeps running.

## Run it on a schedule instead
- **Windows Task Scheduler**: create a task that runs `python watcher.py --once` every hour.
- **macOS/Linux cron**: `0 * * * * cd /path/to/folder_watcher && python watcher.py --once`

## Try it yourself
- Send the digest to yourself: email, Slack webhook, or a desktop notification (`plyer`).
- Auto-sort: ask the model for a `category` and move the file into a matching subfolder.
- Watch an "invoices" folder and extract amount/vendor/date into a CSV (combine with foundations/03).
