/** Transport for the RAGZentro AI SDK: fetch, auth, RFC 9457 errors and Server-Sent Events. No dependencies. */

export interface ClientOptions {
  /** The gateway, e.g. https://ragz.example.com (no trailing /api/v1). */
  baseUrl: string;
  /** An organization API key ("rgz_…") or the bootstrap key. */
  apiKey: string;
  /** Defaults to the global fetch. */
  fetch?: typeof fetch;
  /** Per-request timeout for non-streaming calls, ms (default 60 s). */
  timeoutMs?: number;
}

export interface RequestOptions {
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined>;
  signal?: AbortSignal;
}

export interface Requester {
  request<T = unknown>(method: string, path: string, options?: RequestOptions): Promise<T>;
}

/** An error response from the API (RFC 9457 problem details). */
export class RagzentroError extends Error {
  readonly status: number;
  readonly title: string;
  readonly detail: string | undefined;
  readonly correlationId: string | null;

  constructor(status: number, title: string, detail: string | undefined, correlationId: string | null) {
    super(`${status} ${title}${detail ? `: ${detail}` : ""}`);
    this.name = "RagzentroError";
    this.status = status;
    this.title = title;
    this.detail = detail;
    this.correlationId = correlationId;
  }
}

export interface ServerEvent {
  event: string;
  data: Record<string, unknown>;
}

export class Transport implements Requester {
  readonly #base: string;
  readonly #key: string;
  readonly #fetch: typeof fetch;
  readonly #timeout: number;

  constructor(options: ClientOptions) {
    if (!options.baseUrl) throw new Error("baseUrl is required");
    if (!options.apiKey) throw new Error("apiKey is required");
    this.#base = options.baseUrl.replace(/\/+$/, "");
    this.#key = options.apiKey;
    this.#fetch = options.fetch ?? globalThis.fetch.bind(globalThis);
    this.#timeout = options.timeoutMs ?? 60_000;
  }

  url(path: string, query?: RequestOptions["query"]): string {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(query ?? {})) if (v !== undefined) params.set(k, String(v));
    const qs = params.toString();
    return `${this.#base}${path}${qs ? `?${qs}` : ""}`;
  }

  async #send(method: string, path: string, options: RequestOptions, accept: string, timeout: boolean): Promise<Response> {
    const signals = [options.signal, timeout ? AbortSignal.timeout(this.#timeout) : undefined].filter((s): s is AbortSignal => Boolean(s));
    const res = await this.#fetch(this.url(path, options.query), {
      method,
      headers: {
        Authorization: `Bearer ${this.#key}`,
        Accept: accept,
        ...(options.body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: signals.length ? AbortSignal.any(signals) : undefined,
    });
    if (!res.ok) {
      let problem: { title?: string; detail?: string } = {};
      try {
        problem = (await res.json()) as typeof problem;
      } catch {
        /* not JSON */
      }
      throw new RagzentroError(res.status, problem.title ?? res.statusText ?? "Error", problem.detail, res.headers.get("X-Correlation-ID"));
    }
    return res;
  }

  async request<T = unknown>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
    const res = await this.#send(method, path, options, "application/json", true);
    if (res.status === 204) return undefined as T;
    const type = res.headers.get("Content-Type") ?? "";
    return (type.includes("json") ? await res.json() : await res.text()) as T;
  }

  /** POST (or GET) an endpoint that answers with Server-Sent Events and yield each event as it arrives. */
  async *stream(method: string, path: string, body?: unknown, options: Omit<RequestOptions, "body"> = {}): AsyncGenerator<ServerEvent> {
    const res = await this.#send(method, path, { ...options, body }, "text/event-stream", false);
    if (!res.body) return;
    yield* parseSse(res.body);
  }
}

/** Parse a Server-Sent Events byte stream (event + data lines, blank-line separated). */
export async function* parseSse(body: ReadableStream<Uint8Array>): AsyncGenerator<ServerEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done });
    let cut: number;
    while ((cut = buffer.search(/\r?\n\r?\n/)) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut).replace(/^\r?\n\r?\n/, "");
      let event = "message";
      const data: string[] = [];
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
      }
      if (data.length) yield { event, data: JSON.parse(data.join("\n")) as Record<string, unknown> };
    }
    if (done) return;
  }
}
