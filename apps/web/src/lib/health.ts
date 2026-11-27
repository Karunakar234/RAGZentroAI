/**
 * Platform health model shared by the BFF route (`/api/health`) and the UI.
 * The gateway reports statuses in upper case (Java enums); we normalize them here
 * and never trust the upstream payload shape blindly.
 */

export type HealthStatus = "up" | "degraded" | "down";

export interface ComponentHealth {
  name: string;
  status: HealthStatus;
  required: boolean;
  latencyMs: number | null;
  details: Record<string, string | number | boolean>;
}

export interface PlatformHealth {
  status: HealthStatus;
  version: string | null;
  checkedAt: string;
  components: ComponentHealth[];
}

const STATUSES: readonly HealthStatus[] = ["up", "degraded", "down"];

export function toStatus(value: unknown): HealthStatus {
  const s = typeof value === "string" ? value.toLowerCase() : "";
  return (STATUSES as readonly string[]).includes(s) ? (s as HealthStatus) : "down";
}

function toDetails(value: unknown): Record<string, string | number | boolean> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const out: Record<string, string | number | boolean> = {};
  for (const [k, v] of Object.entries(value)) {
    if (typeof v === "string" || typeof v === "number" || typeof v === "boolean") out[k] = v;
  }
  return out;
}

/** Turn the gateway's `/api/v1/health` JSON into a safe, typed PlatformHealth. */
export function normalizeGatewayHealth(payload: unknown, now: Date = new Date()): PlatformHealth {
  const p = (payload && typeof payload === "object" ? payload : {}) as Record<string, unknown>;
  const raw = Array.isArray(p.components) ? p.components : [];
  const gateway: ComponentHealth = {
    name: "api-gateway",
    status: "up",
    required: true,
    latencyMs: null,
    details: typeof p.version === "string" ? { version: p.version } : {},
  };
  const components = raw
    .filter((c): c is Record<string, unknown> => !!c && typeof c === "object")
    .map<ComponentHealth>((c) => ({
      name: typeof c.name === "string" ? c.name : "unknown",
      status: toStatus(c.status),
      required: c.required === true,
      latencyMs: typeof c.latencyMs === "number" ? c.latencyMs : null,
      details: toDetails(c.details),
    }));
  return {
    status: toStatus(p.status),
    version: typeof p.version === "string" ? p.version : null,
    checkedAt: now.toISOString(),
    components: [gateway, ...components],
  };
}

/** Health reported when the gateway itself cannot be reached. */
export function gatewayUnreachable(reason: string, now: Date = new Date()): PlatformHealth {
  return {
    status: "down",
    version: null,
    checkedAt: now.toISOString(),
    components: [{ name: "api-gateway", status: "down", required: true, latencyMs: null, details: { error: reason } }],
  };
}

export const STATUS_LABEL: Record<HealthStatus, string> = {
  up: "Operational",
  degraded: "Degraded",
  down: "Unavailable",
};
