/** Command palette (v0.15): items and ranking. Pure, so it is unit-tested. */

export type PaletteGroup = "Actions" | "Pages" | "Knowledge bases" | "Documents" | "Conversations" | "Agent runs" | "Multi-agent runs";

export const GROUP_ORDER: PaletteGroup[] = ["Actions", "Pages", "Knowledge bases", "Documents", "Conversations", "Agent runs", "Multi-agent runs"];

export interface PaletteItem {
  id: string;
  group: PaletteGroup;
  label: string;
  /** Extra searchable text shown under the label (e.g. the knowledge base of a document). */
  hint?: string;
  href?: string;
  /** Named client-side action, run by the palette component. */
  action?: "toggle-theme";
  keywords?: string[];
}

const norm = (s: string) => s.toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "");

/** 0 = no match. Every query word must appear; prefix and word-start matches rank higher. */
export function score(item: PaletteItem, query: string): number {
  const words = norm(query).split(/\s+/).filter(Boolean);
  if (words.length === 0) return 1;
  const label = norm(item.label);
  const rest = norm([item.hint ?? "", ...(item.keywords ?? [])].join(" "));
  let total = 0;
  for (const w of words) {
    if (label.startsWith(w)) total += 30;
    else if (new RegExp(`(^|[\\s/._-])${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`).test(label)) total += 20;
    else if (label.includes(w)) total += 10;
    else if (rest.includes(w)) total += 4;
    else return 0;
  }
  return total;
}

/** Matching items, grouped in GROUP_ORDER, best first within a group, at most `perGroup` each. */
export function rank(items: PaletteItem[], query: string, perGroup = 6): PaletteItem[] {
  const scored = items.map((item, i) => ({ item, i, s: score(item, query) })).filter((x) => x.s > 0);
  const out: PaletteItem[] = [];
  for (const group of GROUP_ORDER) {
    const inGroup = scored.filter((x) => x.item.group === group).sort((a, b) => b.s - a.s || a.i - b.i);
    out.push(...inGroup.slice(0, query.trim() ? perGroup : group === "Actions" || group === "Pages" ? 30 : 3).map((x) => x.item));
  }
  return out;
}

/** Arrow-key movement that wraps around. */
export function move(index: number, delta: number, length: number): number {
  if (length === 0) return 0;
  return (index + delta + length) % length;
}
