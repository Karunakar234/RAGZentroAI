/** Knowledge graph (v0.9): types mirroring the graph API, plus pure helpers for the Graph Explorer. */

export type EntityType = "person" | "organization" | "team" | "product" | "project" | "place" | "event" | "concept"
  | "document" | "other";

export interface GraphStats {
  graph_model: string | null;
  entities: number;
  relations: number;
  communities: number;
  documents: Partial<Record<"off" | "extracted" | "partial" | "failed", number>>;
}

export interface EntityRow {
  id: string;
  name: string;
  type: EntityType;
  mentions: number;
  degree: number;
}

export interface RelationRow {
  id: string;
  type: string;
  source_id: string;
  source_name: string;
  target_id: string;
  target_name: string;
  evidence: { chunk_id: string; document_id: string; description: string | null }[] | null;
}

export interface MentionRow {
  chunk_id: string;
  document_id: string;
  title: string;
  chunk_index: number;
  page_number: number | null;
  description: string | null;
  excerpt: string;
}

export interface EntityDetail {
  id: string;
  name: string;
  type: EntityType;
  relations: RelationRow[];
  mentions: MentionRow[];
}

export interface Community {
  id: string;
  title: string;
  summary: string;
  entity_ids: string[];
  chunk_ids: string[];
  model: string;
  size: number;
  created_at: string;
}

export interface BuildResult {
  built: number;
  failed: number;
  skipped: number;
  data: Community[];
}

/** "located_in" → "located in". */
export function relationLabel(type: string): string {
  return type.replaceAll("_", " ");
}

/** A relation read from the point of view of one entity: direction, verb and the other side. */
export function relationFrom(entityId: string, r: RelationRow): { outgoing: boolean; verb: string; otherId: string; otherName: string } {
  const outgoing = r.source_id === entityId;
  return {
    outgoing,
    verb: relationLabel(r.type),
    otherId: outgoing ? r.target_id : r.source_id,
    otherName: outgoing ? r.target_name : r.source_name,
  };
}

export function describeGraph(s: GraphStats | undefined): string {
  if (!s) return "";
  if (!s.graph_model) return "The knowledge graph is off for this knowledge base.";
  const docs = s.documents;
  const parts = [`${s.entities} entities`, `${s.relations} relations`, `${s.communities} topic summaries`];
  const issues = [docs.partial ? `${docs.partial} partial` : "", docs.failed ? `${docs.failed} failed` : ""].filter(Boolean);
  return `${parts.join(" · ")}${issues.length ? ` · documents: ${issues.join(", ")}` : ""}`;
}

export interface Placed {
  id: string;
  name: string;
  x: number;
  y: number;
  label: string;
  outgoing: boolean;
}

/** Neighbours of an entity placed on a circle (deterministic: sorted by name), at most `max`. */
export function radialLayout(detail: EntityDetail, radius: number, max = 12): Placed[] {
  const seen = new Map<string, Placed>();
  const neighbours = detail.relations
    .map((r) => ({ r, ...relationFrom(detail.id, r) }))
    .filter((n) => n.otherId !== detail.id)
    .sort((a, b) => a.otherName.localeCompare(b.otherName) || a.verb.localeCompare(b.verb));
  for (const n of neighbours) {
    const existing = seen.get(n.otherId);
    if (existing) {
      if (!existing.label.split(", ").includes(n.verb)) existing.label += `, ${n.verb}`;
      continue;
    }
    if (seen.size >= max) continue;
    seen.set(n.otherId, { id: n.otherId, name: n.otherName, x: 0, y: 0, label: n.verb, outgoing: n.outgoing });
  }
  const placed = [...seen.values()];
  placed.forEach((p, i) => {
    const angle = (2 * Math.PI * i) / Math.max(placed.length, 1) - Math.PI / 2;
    p.x = Math.round(radius * Math.cos(angle));
    p.y = Math.round(radius * Math.sin(angle));
  });
  return placed;
}
