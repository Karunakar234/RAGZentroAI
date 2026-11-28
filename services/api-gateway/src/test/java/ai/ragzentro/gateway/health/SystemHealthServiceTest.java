package ai.ragzentro.gateway.health;

import static ai.ragzentro.gateway.health.ComponentHealth.Status.DEGRADED;
import static ai.ragzentro.gateway.health.ComponentHealth.Status.DOWN;
import static ai.ragzentro.gateway.health.ComponentHealth.Status.UP;
import static org.assertj.core.api.Assertions.assertThat;

import java.util.List;
import java.util.Map;

import ai.ragzentro.gateway.config.RagzProperties;

import org.junit.jupiter.api.Test;
import org.slf4j.MDC;

class SystemHealthServiceTest {

    private static HealthProbe fixed(String name, ComponentHealth.Status status, boolean required) {
        return () -> new ComponentHealth(name, status, required, 1, Map.of());
    }

    private static SystemHealthService service(HealthProbe... probes) {
        return new SystemHealthService(List.of(probes), new RagzProperties("0.1.0", null, null, null, null));
    }

    @Test
    void allUp() {
        var result = service(fixed("database", UP, true), fixed("ai-engine", UP, false)).check();
        assertThat(result.status()).isEqualTo(UP);
        assertThat(result.version()).isEqualTo("0.1.0");
        assertThat(result.components()).extracting(ComponentHealth::name).containsExactly("database", "ai-engine");
    }

    @Test
    void optionalDependencyDownOrDegradedDegradesOverall() {
        assertThat(service(fixed("database", UP, true), fixed("ai-engine", DOWN, false)).check().status()).isEqualTo(DEGRADED);
        assertThat(service(fixed("database", UP, true), fixed("ai-engine", DEGRADED, false)).check().status()).isEqualTo(DEGRADED);
    }

    @Test
    void requiredDependencyDownTakesOverallDown() {
        assertThat(service(fixed("database", DOWN, true), fixed("ai-engine", UP, false)).check().status()).isEqualTo(DOWN);
    }

    @Test
    void probeThatThrowsIsReportedAsDownWithoutCrashing() {
        HealthProbe broken = () -> {
            throw new IllegalStateException("password=hunter2");
        };
        var result = service(fixed("database", UP, true), broken).check();
        assertThat(result.status()).isEqualTo(DOWN);
        assertThat(result.components().toString()).doesNotContain("hunter2");
    }

    @Test
    void probesRunInParallel() {
        HealthProbe slow = () -> {
            try {
                Thread.sleep(300);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            return new ComponentHealth("slow", UP, false, 300, Map.of());
        };
        long start = System.nanoTime();
        service(slow, slow, slow, slow).check();
        assertThat((System.nanoTime() - start) / 1_000_000).isLessThan(1000);
    }

    @Test
    void correlationIdIsPropagatedToProbeThreads() {
        MDC.put("correlationId", "corr-abcdefgh");
        try {
            HealthProbe capturing = () -> new ComponentHealth("x", UP, false, 0, Map.of("cid", String.valueOf(MDC.get("correlationId"))));
            var result = service(capturing).check();
            assertThat(result.components().getFirst().details()).containsEntry("cid", "corr-abcdefgh");
        } finally {
            MDC.clear();
        }
    }
}
