"use client";

import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from "react";

import { fetchKnowledgeBases } from "@/components/knowledge-bases";
import { toggleTheme } from "@/components/theme-toggle";
import { getJson } from "@/lib/knowledge";
import { NAVIGATION } from "@/lib/navigation";
import { move, type PaletteItem, rank } from "@/lib/palette";
import { cn } from "@/lib/utils";

interface Named { id: string; title?: string; question?: string; task?: string; filename?: string; name?: string }

const ACTIONS: PaletteItem[] = [
  { id: "new-chat", group: "Actions", label: "New chat", href: "/chat", keywords: ["ask", "question"] },
  { id: "new-agent", group: "Actions", label: "Run an agent", href: "/agents", keywords: ["research", "task"] },
  { id: "new-team", group: "Actions", label: "Run a team of agents", href: "/multi-agent", keywords: ["multi-agent", "orchestration"] },
  { id: "new-prompt", group: "Actions", label: "New prompt", href: "/prompts?new=1", keywords: ["template", "library"] },
  { id: "new-key", group: "Actions", label: "Create an API key", href: "/api-keys", keywords: ["token", "developer"] },
  { id: "upload", group: "Actions", label: "Upload documents", href: "/knowledge", keywords: ["file", "ingest"] },
  { id: "theme", group: "Actions", label: "Toggle dark / light theme", action: "toggle-theme", keywords: ["dark", "light", "mode"] },
];

const PAGES: PaletteItem[] = NAVIGATION.flatMap((g) => g.items.filter((i) => i.available).map((i): PaletteItem => ({
  id: `page:${i.href}`, group: "Pages", label: i.label, href: i.href, hint: g.title,
})));

/** Fetched only while the palette is open; a failing source just contributes nothing. */
async function list(url: string): Promise<Named[]> {
  try {
    return (await getJson<{ data: Named[] }>(url)).data ?? [];
  } catch {
    return [];
  }
}

async function searchData(): Promise<PaletteItem[]> {
  const kbs = await fetchKnowledgeBases().catch(() => []);
  const [docs, convs, runs, teams] = await Promise.all([
    Promise.all(kbs.slice(0, 5).map(async (kb) => (await list(`/api/knowledge-bases/${kb.id}/documents`))
      .map((d): PaletteItem => ({ id: `doc:${d.id}`, group: "Documents", label: d.filename ?? d.title ?? "Document",
        hint: kb.name, href: `/knowledge/${kb.id}?doc=${d.id}` })))).then((x) => x.flat()),
    list("/api/conversations"),
    list("/api/agent-runs"),
    list("/api/orchestrations"),
  ]);
  return [
    ...kbs.map((kb): PaletteItem => ({ id: `kb:${kb.id}`, group: "Knowledge bases", label: kb.name, href: `/knowledge/${kb.id}` })),
    ...docs,
    ...convs.map((c): PaletteItem => ({ id: `conv:${c.id}`, group: "Conversations", label: c.title ?? "Conversation",
      href: `/chat?conversation=${c.id}` })),
    ...runs.map((r): PaletteItem => ({ id: `run:${r.id}`, group: "Agent runs", label: r.question ?? "Agent run", href: `/agents?run=${r.id}` })),
    ...teams.map((o): PaletteItem => ({ id: `team:${o.id}`, group: "Multi-agent runs", label: o.task ?? "Multi-agent run",
      href: `/multi-agent?run=${o.id}` })),
  ];
}

/** Ctrl/Cmd+K anywhere, or the search box in the header. A native modal <dialog> keeps focus inside it. */
export function CommandPalette() {
  const router = useRouter();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const data = useQuery({ queryKey: ["palette"], queryFn: searchData, enabled: open, staleTime: 30_000 });

  const results = useMemo(() => rank([...ACTIONS, ...PAGES, ...(data.data ?? [])], query), [data.data, query]);

  function show() {
    setQuery("");
    setActive(0);
    setOpen(true);
    dialogRef.current?.showModal();
    inputRef.current?.focus();
  }

  function close() {
    dialogRef.current?.close();
  }

  useEffect(() => {
    function onKey(e: globalThis.KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (dialogRef.current?.open) close();
        else show();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  function run(item: PaletteItem | undefined) {
    if (!item) return;
    close();
    if (item.action === "toggle-theme") toggleTheme();
    else if (item.href) router.push(item.href);
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => move(i, e.key === "ArrowDown" ? 1 : -1, results.length));
    } else if (e.key === "Enter") {
      e.preventDefault();
      run(results[active]);
    } else if (e.key === "Tab") {
      e.preventDefault(); // the input is the only stop; arrows move through the results
    }
  }

  return (
    <>
      <button type="button" onClick={show}
        className="glass hidden h-9 max-w-md flex-1 items-center gap-2 rounded-xl px-3 text-sm text-muted hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50 sm:flex">
        <Search aria-hidden="true" className="h-4 w-4" />
        <span>Search & commands</span>
        <kbd className="ml-auto rounded border border-glass-border px-1.5 text-[10px]">Ctrl K</kbd>
      </button>
      <button type="button" onClick={show} aria-label="Search & commands"
        className="rounded-lg p-2 text-muted hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50 sm:hidden">
        <Search aria-hidden="true" className="h-4 w-4" />
      </button>
      <dialog ref={dialogRef} aria-label="Command palette" onClose={() => setOpen(false)}
        onClick={(e) => { if (e.target === dialogRef.current) close(); }}
        className="glass mx-auto mt-[12vh] w-[min(40rem,calc(100vw-2rem))] rounded-2xl p-0 text-fg backdrop:bg-black/50">
        <div className="flex items-center gap-2 border-b border-glass-border px-3">
          <Search aria-hidden="true" className="h-4 w-4 text-muted" />
          <input ref={inputRef} role="combobox" aria-expanded="true" aria-controls={listId} aria-autocomplete="list"
            aria-label="Search everything" title="Pages, knowledge bases, documents, conversations and runs" value={query}
            aria-activedescendant={results[active] ? `${listId}-${active}` : undefined}
            onChange={(e) => { setQuery(e.target.value); setActive(0); }} onKeyDown={onKeyDown}
            placeholder="Search or type a command…" className="h-12 flex-1 bg-transparent text-sm outline-none placeholder:text-muted" />
          <kbd className="rounded border border-glass-border px-1.5 text-[10px] text-muted">Esc</kbd>
        </div>
        <ul id={listId} role="listbox" aria-label="Results" className="max-h-[60vh] overflow-y-auto p-2">
          {results.length === 0 && <li className="px-3 py-6 text-center text-sm text-muted">{data.isFetching ? "Searching…" : "No results."}</li>}
          {results.map((item, i) => {
            const header = item.group !== results[i - 1]?.group ? item.group : null;
            return (
              <li key={item.id} role="presentation">
                {header && <p role="presentation" className="px-3 pb-1 pt-2 text-[11px] font-medium uppercase tracking-wider text-muted">{header}</p>}
                <div id={`${listId}-${i}`} role="option" aria-selected={i === active} onMouseEnter={() => setActive(i)}
                  onClick={() => run(item)}
                  className={cn("flex cursor-pointer items-baseline gap-2 rounded-lg px-3 py-2 text-sm", i === active ? "bg-glass-strong text-fg" : "text-muted")}>
                  <span className="truncate">{item.label}</span>
                  {item.hint && <span className="ml-auto shrink-0 truncate text-xs text-muted">{item.hint}</span>}
                </div>
              </li>
            );
          })}
        </ul>
      </dialog>
    </>
  );
}
