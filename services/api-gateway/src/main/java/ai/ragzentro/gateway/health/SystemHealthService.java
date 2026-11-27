package ai.ragzentro.gateway.health;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.Map;

import ai.ragzentro.gateway.config.RagzProperties;

import org.slf4j.MDC;
import org.springframework.stereotype.Service;

/** Runs all probes in parallel on virtual threads and derives the overall status. */
@Service
public class SystemHealthService {

    public record SystemHealth(String service, String version, ComponentHealth.Status status, List<ComponentHealth> components) { }

    private static final Duration PROBE_DEADLINE = Duration.ofSeconds(5);

    private final List<HealthProbe> probes;
    private final String version;

    public SystemHealthService(List<HealthProbe> probes, RagzProperties props) {
        this.probes = List.copyOf(probes);
        this.version = props.version();
    }

    public SystemHealth check() {
        Map<String, String> mdc = MDC.getCopyOfContextMap();
        List<ComponentHealth> results = new ArrayList<>();
        try (ExecutorService pool = Executors.newVirtualThreadPerTaskExecutor()) {
            List<Future<ComponentHealth>> futures = probes.stream().map(p -> pool.submit(() -> {
                if (mdc != null) {
                    MDC.setContextMap(mdc);  // propagate correlation ID to probe threads
                }
                try {
                    return p.check();
                } finally {
                    MDC.clear();
                }
            })).toList();
            for (int i = 0; i < futures.size(); i++) {
                try {
                    results.add(futures.get(i).get(PROBE_DEADLINE.toMillis(), TimeUnit.MILLISECONDS));
                } catch (TimeoutException e) {
                    futures.get(i).cancel(true);
                    results.add(ComponentHealth.down(probes.get(i).getClass().getSimpleName(), true, PROBE_DEADLINE.toMillis(), e));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    results.add(ComponentHealth.down(probes.get(i).getClass().getSimpleName(), true, 0, e));
                } catch (Exception e) {
                    results.add(ComponentHealth.down(probes.get(i).getClass().getSimpleName(), true, 0, e));
                }
            }
        }
        return new SystemHealth("api-gateway", version, overall(results), List.copyOf(results));
    }

    static ComponentHealth.Status overall(List<ComponentHealth> results) {
        boolean requiredDown = results.stream().anyMatch(r -> r.required() && r.status() == ComponentHealth.Status.DOWN);
        if (requiredDown) {
            return ComponentHealth.Status.DOWN;
        }
        boolean anyNotUp = results.stream().anyMatch(r -> r.status() != ComponentHealth.Status.UP);
        return anyNotUp ? ComponentHealth.Status.DEGRADED : ComponentHealth.Status.UP;
    }
}
