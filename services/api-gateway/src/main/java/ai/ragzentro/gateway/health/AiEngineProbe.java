package ai.ragzentro.gateway.health;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import ai.ragzentro.gateway.config.RagzProperties;
import ai.ragzentro.gateway.web.CorrelationIdFilter;

import org.slf4j.MDC;
import org.springframework.stereotype.Component;

/**
 * Calls the ai-engine readiness endpoint. The ai-engine is not required for the gateway to serve
 * non-AI requests, so failures degrade overall health rather than taking it down.
 *
 * <p>Uses the JDK HTTP client directly to keep the dependency surface small.
 */
@Component
public class AiEngineProbe implements HealthProbe {

    private static final Pattern STATUS = Pattern.compile("\"status\"\\s*:\\s*\"(up|degraded|down)\"");

    private final RagzProperties.AiEngine config;
    private final HttpClient http;

    public AiEngineProbe(RagzProperties props) {
        this.config = props.aiEngine();
        this.http = HttpClient.newBuilder().connectTimeout(config.timeout()).build();
    }

    @Override
    public ComponentHealth check() {
        long start = System.nanoTime();
        try {
            HttpRequest.Builder req = HttpRequest.newBuilder(URI.create(config.baseUrl() + "/health/ready"))
                .timeout(config.timeout())
                .header("Accept", "application/json")
                .GET();
            String correlationId = MDC.get(CorrelationIdFilter.MDC_KEY);
            if (correlationId != null) {
                req.header(CorrelationIdFilter.HEADER, correlationId);
            }
            if (!config.internalToken().isBlank()) {
                req.header("X-Internal-Token", config.internalToken());
            }
            HttpResponse<String> res = http.send(req.build(), HttpResponse.BodyHandlers.ofString());
            long ms = (System.nanoTime() - start) / 1_000_000;
            Matcher m = STATUS.matcher(res.body() == null ? "" : res.body());
            String reported = m.find() ? m.group(1) : "unknown";
            ComponentHealth.Status status = switch (reported) {
                case "up" -> ComponentHealth.Status.UP;
                case "degraded" -> ComponentHealth.Status.DEGRADED;
                default -> ComponentHealth.Status.DOWN;
            };
            return new ComponentHealth("ai-engine", status, false, ms, Map.of("httpStatus", res.statusCode(), "reported", reported));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return ComponentHealth.down("ai-engine", false, (System.nanoTime() - start) / 1_000_000, e);
        } catch (Exception e) {
            return ComponentHealth.down("ai-engine", false, (System.nanoTime() - start) / 1_000_000, e);
        }
    }
}
