/** Types mirroring the gateway's model API, plus small helpers shared by the UI. */

export interface Capabilities {
  chat: boolean;
  streaming: boolean;
  embeddings: boolean;
  tools: boolean | null;
  vision: boolean | null;
  thinking: boolean | null;
}

export interface ModelInfo {
  id: string;
  provider: string;
  name: string;
  capabilities: Capabilities;
  context_length: number | null;
  local: boolean;
}

export interface ProviderStatus {
  name: string;
  status: "up" | "down";
  error: string | null;
  model_count: number;
}

export interface ModelsResponse {
  data: ModelInfo[];
  providers: ProviderStatus[];
}

export interface Provider {
  id: string | null;
  name: string;
  kind: "ollama" | "openai_compatible";
  base_url: string;
  enabled: boolean;
  has_api_key: boolean;
  api_key_hint: string | null;
  source: "builtin" | "user";
  created_at: string | null;
}

export interface UsageTotals {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated: boolean;
}

export interface Cost {
  usd: number | null;
  currency: "USD";
  estimated: boolean;
}

export interface Attempt {
  model: string;
  error: string;
}

export interface UsageRow {
  provider: string;
  model: string;
  operation: "chat" | "embedding";
  requests: number;
  errors: number;
  cancelled: number;
  prompt_tokens: number;
  completion_tokens: number;
  tokens_estimated: boolean;
  cost_usd: number | null;
  cost_incomplete: boolean;
  avg_latency_ms: number | null;
}

export interface UsageSummary {
  days: number;
  data: UsageRow[];
  totals: {
    requests: number;
    prompt_tokens: number;
    completion_tokens: number;
    cost_usd: number;
    cost_incomplete: boolean;
    tokens_estimated: boolean;
  };
}

/** Readable messages for the gateway's error codes (never show raw upstream text). */
export const ERROR_TEXT: Record<string, string> = {
  provider_unavailable: "the provider could not be reached",
  provider_timeout: "the provider timed out",
  provider_auth_failed: "the provider rejected its API key",
  provider_rate_limited: "the provider's rate limit was reached",
  model_not_found: "the model is not installed / available",
  unknown_provider: "no such provider is configured",
  invalid_request: "the request was rejected as invalid",
  provider_misconfigured: "the provider is misconfigured",
  provider_error: "the provider returned an error",
  client_disconnected: "stopped",
};

export function describeError(code: string): string {
  return ERROR_TEXT[code] ?? code.replaceAll("_", " ");
}

/** Format a USD amount: tiny API costs need more decimals than dollars do. */
export function formatUsd(value: number | null): string {
  if (value === null) return "unknown";
  if (value === 0) return "$0";
  if (value < 0.01) return `$${value.toPrecision(2)}`;
  return `$${value.toFixed(2)}`;
}

export function formatTokens(n: number): string {
  return new Intl.NumberFormat("en-US").format(n);
}

export async function readProblem(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: string; title?: string; code?: string };
    return body.detail ?? body.title ?? `HTTP ${res.status}`;
  } catch {
    return `HTTP ${res.status}`;
  }
}
