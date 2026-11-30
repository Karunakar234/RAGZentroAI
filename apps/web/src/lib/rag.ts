/** Types and helpers for conversational RAG (v0.4). */

export interface Citation {
  source: string; // "S1"
  chunk_id: string;
  document_id: string;
  document_version: number;
  title: string;
  chunk_index: number;
  page: number | null;
  headings: string[];
  excerpt: string;
  score: number;
  cited: boolean;
  knowledge_base_id?: string | null;
  knowledge_base_name?: string | null;
  kind?: "document" | "web" | "topic" | "data" | "tool";
  url?: string | null;
  grade?: string | null;
  /** v0.9: knowledge-graph facts this passage states, e.g. "Priya Nair —manages→ Data Platform Team". */
  graph_facts?: string[];
  /** v0.9: for topic summaries, the passages the summary was written from. */
  evidence?: { chunk_id: string; document_id: string; title: string; chunk_index: number; page: number | null }[];
  /** v0.10: how the text was obtained, and the image it came from. */
  modality?: "text" | "ocr" | "table" | "image_description";
  asset_id?: string | null;
  described_by?: string | null;
  /** v0.11: the SQL that produced a "data" source (a query result over the knowledge base's tables). */
  sql?: string | null;
  /** v0.12: the "server.tool" whose output a "tool" source is. */
  tool?: string | null;
}

export interface CorrectiveTrace {
  mode: "off" | "auto";
  attempts: { attempt: number; queries: string[]; found: number; note?: string }[];
  dropped: { title: string; chunk_index: number; reason: string }[];
  uncovered: string[];
  web: { used: boolean; results?: number; error?: string } | null;
  model_calls: number;
  ms?: number;
}

export interface Claim {
  sentence: string;
  sources: string[];
  support: number | null;
  verdict: "supported" | "unsupported" | "uncited" | "too short to check";
  by: "lexical" | "model";
}

export interface Verification {
  method: "lexical" | "model";
  checked: number;
  supported: number;
  unsupported: Claim[];
  claims: Claim[];
}

/** Short human summary of the corrective steps, or null when nothing notable happened. */
export function describeCorrective(t: CorrectiveTrace | null | undefined): string | null {
  if (!t || t.mode === "off") return null;
  const parts: string[] = [];
  if (t.dropped.length) parts.push(`${t.dropped.length} irrelevant passage${t.dropped.length === 1 ? "" : "s"} dropped`);
  for (const a of t.attempts) parts.push(a.found ? `retry ${a.attempt} found ${a.found} passage${a.found === 1 ? "" : "s"}` : `retry ${a.attempt} found nothing`);
  if (t.uncovered.length) parts.push(`not covered: ${t.uncovered.join("; ")}`);
  if (t.web?.used) parts.push(`${t.web.results} web result${t.web.results === 1 ? "" : "s"} used`);
  return parts.length ? parts.join(" · ") : null;
}

export function describeVerification(v: Verification | null | undefined): string | null {
  if (!v || v.checked + v.unsupported.length === 0) return null;
  const flagged = v.unsupported.length;
  return flagged
    ? `${flagged} statement${flagged === 1 ? "" : "s"} not clearly supported by the cited sources`
    : `All ${v.checked} cited statement${v.checked === 1 ? "" : "s"} matched their sources`;
}

export type RoutingMode = "off" | "auto" | "expand";

export interface QueryPlan {
  intent: "chitchat" | "lookup" | "multi_part" | "comparison";
  mode: "none" | "single" | "multi_query" | "decompose";
  queries: string[];
  sub_questions: string[];
  strategy: string | null;
  keyword_weight: number | null;
  reason: string;
  source: string;
}

const INTENT_TEXT: Record<QueryPlan["intent"], string> = {
  chitchat: "Small talk", lookup: "Lookup", multi_part: "Multi-part question", comparison: "Comparison",
};

/** One line describing what the router decided. */
export function describePlan(p: QueryPlan): string {
  const parts = [INTENT_TEXT[p.intent] ?? p.intent];
  if (p.mode === "decompose") parts.push(`split into ${p.sub_questions.length} sub-questions`);
  if (p.mode === "multi_query") parts.push(`${p.queries.length - 1 - p.sub_questions.length} rephrasings`);
  if (p.keyword_weight) parts.push("keyword-weighted");
  if (p.source === "model") parts.push("planned by the model");
  else if (p.source.startsWith("rules (")) parts.push("rules (model plan unusable)");
  return parts.join(" · ");
}

export type AnswerStatus = "complete" | "insufficient_evidence" | "error" | "cancelled";

export interface StoredMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  standalone_query: string | null;
  citations: Citation[];
  status: AnswerStatus;
  model: string | null;
  error_code: string | null;
  plan?: (QueryPlan & { corrective?: CorrectiveTrace | null; verification?: Verification | null }) | null;
  created_at: string;
}

export interface Conversation {
  id: string;
  knowledge_base_id: string;
  title: string;
  model: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetail extends Conversation {
  messages: StoredMessage[];
}

/** One rendered turn in the UI (either loaded or being streamed). */
export interface Turn {
  key: string;
  question: string;
  answer: string;
  status: AnswerStatus | "streaming" | "retrieving";
  sources: Citation[];
  standaloneQuery: string | null;
  model: string | null;
  error: string | null;
  plan?: QueryPlan | null;
  corrective?: CorrectiveTrace | null;
  verification?: Verification | null;
  usedWeb?: boolean;
  /** v0.13: memories about the user that were added to the prompt. */
  memories?: { ref: string; id: string; kind: string; category: string; content: string }[];
}

export type Segment = { kind: "text"; text: string } | { kind: "cite"; id: string };

/** Split an answer into text and citation markers ([S1], [S1, S2], [S1][S2]) for rendering. */
export function segmentAnswer(answer: string): Segment[] {
  const out: Segment[] = [];
  const re = /\[\s*([SWDT]\d+(?:\s*[,;]\s*[SWDT]\d+)*)\s*\]/gi;
  let last = 0;
  for (const m of answer.matchAll(re)) {
    if (m.index > last) out.push({ kind: "text", text: answer.slice(last, m.index) });
    for (const id of m[1].split(/\s*[,;]\s*/)) out.push({ kind: "cite", id: id.toUpperCase() });
    last = m.index + m[0].length;
  }
  if (last < answer.length) out.push({ kind: "text", text: answer.slice(last) });
  return out;
}

/** Rebuild UI turns from stored messages (user message followed by its assistant reply). */
export function turnsFromMessages(messages: StoredMessage[]): Turn[] {
  const turns: Turn[] = [];
  for (const m of messages) {
    if (m.role === "user") {
      turns.push({ key: m.id, question: m.content, answer: "", status: "cancelled", sources: [], standaloneQuery: null, model: null, error: null });
    } else if (turns.length) {
      const t = turns[turns.length - 1];
      Object.assign(t, {
        answer: m.content, status: m.status, sources: m.citations, standaloneQuery: m.standalone_query, model: m.model,
        plan: m.plan ?? null, corrective: m.plan?.corrective ?? null, verification: m.plan?.verification ?? null,
        usedWeb: m.citations.some((c) => c.kind === "web"),
        error: m.status === "error" ? "The answer could not be completed." : null,
      });
    }
  }
  return turns;
}

export function citationLabel(c: Pick<Citation, "title" | "page" | "headings"> & { knowledge_base_name?: string | null }): string {
  const where = [c.page ? `p. ${c.page}` : null, c.headings.length ? c.headings.join(" › ") : null].filter(Boolean);
  const base = c.knowledge_base_name ? `${c.knowledge_base_name} / ${c.title}` : c.title;
  return where.length ? `${base} · ${where.join(" · ")}` : base;
}
