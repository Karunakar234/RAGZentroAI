import { describe, expect, it } from "vitest";

import { parseSse, type SseEvent } from "./sse";

function streamOf(chunks: (string | Uint8Array)[]): ReadableStream<Uint8Array> {
  const enc = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const c of chunks) controller.enqueue(typeof c === "string" ? enc.encode(c) : c);
      controller.close();
    },
  });
}

async function collect(chunks: (string | Uint8Array)[]): Promise<SseEvent[]> {
  const out: SseEvent[] = [];
  for await (const e of parseSse(streamOf(chunks))) out.push(e);
  return out;
}

describe("parseSse", () => {
  it("parses named events and ignores comments", async () => {
    expect(await collect([": keep-alive\n\nevent: start\ndata: {\"a\":1}\n\nevent: delta\ndata: hi\n\n"])).toEqual([
      { event: "start", data: '{"a":1}' },
      { event: "delta", data: "hi" },
    ]);
  });

  it("reassembles events split at arbitrary byte boundaries", async () => {
    const whole = "event: delta\ndata: {\"content\":\"Hello\"}\n\nevent: done\ndata: {}\n\n";
    const chunks = whole.split("").map((ch) => ch); // one character per chunk
    expect(await collect(chunks)).toEqual([
      { event: "delta", data: '{"content":"Hello"}' },
      { event: "done", data: "{}" },
    ]);
  });

  it("keeps multi-byte characters intact across chunks", async () => {
    const bytes = new TextEncoder().encode("event: delta\ndata: ünïcödé 🚀\n\n");
    const split = [bytes.slice(0, 22), bytes.slice(22, 31), bytes.slice(31)];
    expect((await collect(split))[0]?.data).toBe("ünïcödé 🚀");
  });

  it("handles CRLF, including a CRLF split between chunks", async () => {
    expect(await collect(["event: a\r\ndata: 1\r", "\n\r\nevent: b\r\ndata: 2\r\n\r\n"])).toEqual([
      { event: "a", data: "1" },
      { event: "b", data: "2" },
    ]);
  });

  it("joins multi-line data, defaults the event name and flushes a final event without a blank line", async () => {
    expect(await collect(["data: line1\ndata: line2\n\ndata: last"])).toEqual([
      { event: "message", data: "line1\nline2" },
      { event: "message", data: "last" },
    ]);
  });
});
