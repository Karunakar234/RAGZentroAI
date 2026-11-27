package ai.ragzentro.gateway.health;

/** A single dependency check. Implementations must be thread-safe and enforce their own timeouts. */
public interface HealthProbe {

    ComponentHealth check();
}
