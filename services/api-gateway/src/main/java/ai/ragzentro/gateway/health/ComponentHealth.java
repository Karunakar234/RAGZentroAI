package ai.ragzentro.gateway.health;

import java.util.Map;

/**
 * Health of one dependency. {@code details} must never contain credentials, URLs with secrets or raw
 * exception messages: only versions, counts, statuses and exception type names.
 */
public record ComponentHealth(String name, Status status, boolean required, long latencyMs, Map<String, Object> details) {

    public enum Status { UP, DEGRADED, DOWN }

    public ComponentHealth {
        details = details == null ? Map.of() : Map.copyOf(details);
    }

    public static ComponentHealth down(String name, boolean required, long latencyMs, Throwable error) {
        return new ComponentHealth(name, Status.DOWN, required, latencyMs, Map.of("error", error.getClass().getSimpleName()));
    }
}
