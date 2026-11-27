import { describe, expect, it } from "vitest";

import { gatewayUnreachable, normalizeGatewayHealth, toStatus } from "./health";

const NOW = new Date("2026-11-27T12:00:00Z");

describe("toStatus", () => {
  it.each([["UP", "up"], ["Degraded", "degraded"], ["down", "down"], ["weird", "down"], [42, "down"], [null, "down"]])(
    "maps %s to %s (unknown values fail safe to down)",
    (input, expected) => expect(toStatus(input)).toBe(expected),
  );
});

describe("normalizeGatewayHealth", () => {
  it("normalizes the gateway payload and prepends the gateway itself", () => {
    const health = normalizeGatewayHealth(
      {
        service: "api-gateway",
        version: "0.1.0",
        status: "DEGRADED",
        components: [
          { name: "database", status: "UP", required: true, latencyMs: 3, details: { pgvector: "0.8.0" } },
          { name: "ai-engine", status: "DOWN", required: false, latencyMs: 12, details: { error: "ConnectException" } },
        ],
      },
      NOW,
    );
    expect(health.status).toBe("degraded");
    expect(health.version).toBe("0.1.0");
    expect(health.checkedAt).toBe("2026-11-27T12:00:00.000Z");
    expect(health.components.map((c) => [c.name, c.status])).toEqual([
      ["api-gateway", "up"], ["database", "up"], ["ai-engine", "down"],
    ]);
    expect(health.components[1]?.details).toEqual({ pgvector: "0.8.0" });
  });

  it("drops non-primitive detail values and survives garbage input", () => {
    const health = normalizeGatewayHealth({ status: "UP", components: [{ name: "x", details: { nested: { a: 1 }, ok: true } }, "junk", null] });
    expect(health.components).toHaveLength(2);
    expect(health.components[1]?.details).toEqual({ ok: true });
    expect(health.components[1]?.status).toBe("down");
    expect(normalizeGatewayHealth("not json").status).toBe("down");
  });
});

describe("gatewayUnreachable", () => {
  it("reports the gateway as down with a reason", () => {
    const h = gatewayUnreachable("timeout", NOW);
    expect(h.status).toBe("down");
    expect(h.components).toEqual([{ name: "api-gateway", status: "down", required: true, latencyMs: null, details: { error: "timeout" } }]);
  });
});
