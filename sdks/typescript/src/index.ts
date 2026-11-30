/** RAGZentro AI SDK for TypeScript / JavaScript (Node 22+, browsers, Deno, Bun). */
import { type ClientOptions, Transport } from "./core.ts";
import { operations } from "./generated.ts";

export { parseSse, RagzentroError, type ClientOptions, type RequestOptions, type ServerEvent } from "./core.ts";
export { OPERATION_COUNT } from "./generated.ts";

type Ops = ReturnType<typeof operations>;

/** Every gateway operation, grouped by API area (generated), plus `request` and `stream` for anything else. */
export class RagzentroClient extends Transport {
  constructor(options: ClientOptions) {
    super(options);
    Object.assign(this, operations(this));
  }
}

// the generated namespaces (client.prompts.list(), client.apiKeys.create(...), …)
// eslint-disable-next-line @typescript-eslint/no-unsafe-declaration-merging
export interface RagzentroClient extends Ops {}
