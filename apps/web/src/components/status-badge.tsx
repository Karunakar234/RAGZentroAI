import { Badge } from "@/components/ui/badge";
import { type HealthStatus, STATUS_LABEL } from "@/lib/health";

const TONE = { up: "ok", degraded: "warn", down: "bad" } as const;

/** Status is conveyed by text as well as color, so it stays accessible. */
export function StatusBadge({ status }: { status: HealthStatus }) {
  return (
    <Badge tone={TONE[status]} data-status={status}>
      <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-current" />
      {STATUS_LABEL[status]}
    </Badge>
  );
}
