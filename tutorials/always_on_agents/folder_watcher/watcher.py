"""
Always-on agent: Folder Watcher
===============================
Most agents wait for you to type. Always-on agents react to EVENTS
(a new file, an email, a webhook) or run on a SCHEDULE.

This one watches a folder. Drop in a .txt / .md / .pdf / .csv file and it:
  1. reads the file
  2. asks the LLM for a structured summary (title, summary, key points, action items)
  3. writes <name>.summary.md to ./summaries
  4. appends a line to ./summaries/DIGEST.md, a running log

Run:   python watcher.py                 # watch ./watched_inbox until Ctrl+C
       python watcher.py --once          # process existing files, then exit
       python watcher.py --folder D:\\Downloads
"""
import argparse
import datetime as dt
import os
import time
from pathlib import Path

import ollama
from pydantic import BaseModel, Field

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
SUPPORTED = {".txt", ".md", ".pdf", ".csv", ".log", ".json"}
MAX_CHARS = 12_000  # keep within a small model's context window


class FileSummary(BaseModel):
    title: str
    summary: str = Field(description="2-3 sentence summary")
    key_points: list[str] = Field(description="3-5 key points")
    action_items: list[str] = Field(default_factory=list, description="Concrete to-dos found in the file, if any")


def read_file(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        return "\n".join(p.extract_text() or "" for p in PdfReader(path).pages)
    return path.read_text(encoding="utf-8", errors="ignore")


def summarize(path: Path) -> FileSummary:
    text = read_file(path)
    truncated = len(text) > MAX_CHARS
    prompt = (f"Summarize this file named '{path.name}'.{' (Truncated; only the start is shown.)' if truncated else ''}\n\n"
              f"{text[:MAX_CHARS]}")
    resp = ollama.chat(model=MODEL, messages=[{"role": "user", "content": prompt}],
                       format=FileSummary.model_json_schema(), options={"temperature": 0.2})
    return FileSummary.model_validate_json(resp.message.content)


def process(path: Path, out_dir: Path) -> Path | None:
    """Summarize one file and write the outputs. Returns the summary path, or None if skipped."""
    if path.suffix.lower() not in SUPPORTED or path.name.startswith((".", "~")):
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{path.stem}.summary.md"
    if target.exists() and target.stat().st_mtime >= path.stat().st_mtime:
        return None  # already up to date

    s = summarize(path)
    body = [f"# {s.title}", f"*Source: `{path.name}` · {dt.datetime.now():%Y-%m-%d %H:%M}*", "", s.summary, "",
            "## Key points", *[f"- {p}" for p in s.key_points]]
    if s.action_items:
        body += ["", "## Action items", *[f"- [ ] {a}" for a in s.action_items]]
    target.write_text("\n".join(body) + "\n", encoding="utf-8")

    with open(out_dir / "DIGEST.md", "a", encoding="utf-8") as digest:
        digest.write(f"- {dt.datetime.now():%Y-%m-%d %H:%M} **{s.title}** ({path.name}): {s.summary}\n")
    return target


def wait_until_stable(path: Path, checks: int = 3, delay: float = 0.5) -> None:
    """Files can fire 'created' before they're fully written (big downloads). Wait for the size to settle."""
    last = -1
    for _ in range(checks * 10):
        size = path.stat().st_size if path.exists() else -1
        if size == last and size > 0:
            return
        last = size
        time.sleep(delay)


def watch(folder: Path, out_dir: Path) -> None:
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    class Handler(FileSystemEventHandler):
        def on_created(self, event):
            self._handle(event)

        def on_modified(self, event):
            self._handle(event)

        def _handle(self, event):
            if event.is_directory:
                return
            path = Path(event.src_path)
            if path.suffix.lower() not in SUPPORTED:
                return
            wait_until_stable(path)
            try:
                if out := process(path, out_dir):
                    print(f"✅ {path.name} → {out.name}")
            except Exception as exc:  # an always-on agent must never crash on one bad file
                print(f"⚠️  {path.name}: {exc}")

    observer = Observer()
    observer.schedule(Handler(), str(folder), recursive=False)
    observer.start()
    print(f"👀 Watching {folder.resolve()} · summaries → {out_dir.resolve()} · Ctrl+C to stop")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()


def main() -> None:
    here = Path(__file__).parent
    ap = argparse.ArgumentParser(description="Summarize new files dropped into a folder.")
    ap.add_argument("--folder", type=Path, default=here / "watched_inbox")
    ap.add_argument("--out", type=Path, default=here / "summaries")
    ap.add_argument("--once", action="store_true", help="process existing files and exit")
    args = ap.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)

    for f in sorted(args.folder.iterdir()):  # catch up on anything already there
        if f.is_file():
            try:
                if out := process(f, args.out):
                    print(f"✅ {f.name} → {out.name}")
            except Exception as exc:
                print(f"⚠️  {f.name}: {exc}")
    if not args.once:
        watch(args.folder, args.out)


if __name__ == "__main__":
    main()
