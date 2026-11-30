/** Memory (v0.13): types mirroring the memory API, plus pure helpers for the Memory page. */

export type MemoryKind = "fact" | "summary" | "episode";

export interface Memory {
  id: string;
  kind: MemoryKind;
  category: "preference" | "profile" | "goal" | "constraint" | "other";
  content: string;
  status: "active" | "superseded";
  replaces: string | null;
  source_kind: "message" | "conversation" | "agent_run" | "user_edit";
  source_id: string | null;
  use_count: number;
  last_used_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface MemorySettings {
  paused: boolean;
  recall: boolean;
}

export interface UsedMemory {
  ref: string;
  id: string;
  kind: MemoryKind;
  category: string;
  content: string;
}

export const KIND_LABEL: Record<MemoryKind, string> = {
  fact: "Facts you told me",
  summary: "Conversation summaries",
  episode: "Research tasks",
};

export const SOURCE_LABEL: Record<Memory["source_kind"], string> = {
  message: "from your message",
  conversation: "from a conversation",
  agent_run: "from an agent run",
  user_edit: "edited by you",
};

/** Memories grouped by kind, in a fixed order, newest first within each group. */
export function groupByKind(memories: Memory[]): [MemoryKind, Memory[]][] {
  const order: MemoryKind[] = ["fact", "summary", "episode"];
  return order
    .map((k): [MemoryKind, Memory[]] => [k, memories.filter((m) => m.kind === k)
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at))])
    .filter(([, list]) => list.length > 0);
}

/** "used 3 times, last on …" or "not used yet". */
export function usage(m: Memory): string {
  if (!m.use_count) return "not used yet";
  return `used ${m.use_count} time${m.use_count === 1 ? "" : "s"}`;
}

/** The status line of the settings. */
export function describeSettings(s: MemorySettings): string {
  if (s.paused && !s.recall) return "Memory is off: nothing is remembered or used.";
  if (s.paused) return "Paused: nothing new is remembered; existing memories are still used.";
  if (!s.recall) return "Memories are remembered but not used in answers.";
  return "On: facts you state about yourself are remembered and used to tailor answers.";
}
