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
  plan?: QueryPlan | null;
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
}

export type Segment = { kind: "text"; text: string } | { kind: "cite"; id: string };

/** Split an answer into text and citation markers ([S1], [S1, S2], [S1][S2]) for rendering. */
export function segmentAnswer(answer: string): Segment[] {
  const out: Segment[] = [];
  const re = /\[\s*(S\d+(?:\s*[,;]\s*S\d+)*)\s*\]/gi;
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
        plan: m.plan ?? null,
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
