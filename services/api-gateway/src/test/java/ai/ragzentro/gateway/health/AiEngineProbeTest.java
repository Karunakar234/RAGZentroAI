package ai.ragzentro.gateway.health;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.concurrent.atomic.AtomicReference;

import ai.ragzentro.gateway.config.RagzProperties;
import com.sun.net.httpserver.HttpServer;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;

/** Exercises the probe against a real local HTTP server (JDK built-in), no mocks of the HTTP client. */
class AiEngineProbeTest {

    private HttpServer server;
    private final AtomicReference<String> lastToken = new AtomicReference<>();
    private final AtomicReference<String> lastCorrelation = new AtomicReference<>();

    private String start(int status, String body, long delayMs) throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/health/ready", ex -> {
            lastToken.set(ex.getRequestHeaders().getFirst("X-Internal-Token"));
            lastCorrelation.set(ex.getRequestHeaders().getFirst("X-Correlation-ID"));
            try {
                Thread.sleep(delayMs);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
            ex.sendResponseHeaders(status, bytes.length);
            ex.getResponseBody().write(bytes);
            ex.close();
        });
        server.start();
        return "http://127.0.0.1:" + server.getAddress().getPort();
    }

    private static AiEngineProbe probe(String url, String token, Duration timeout) {
        return new AiEngineProbe(new RagzProperties("t", null, new RagzProperties.AiEngine(url, token, timeout, null), null, null));
    }

    @AfterEach
    void stop() {
        if (server != null) {
            server.stop(0);
        }
        MDC.clear();
    }

    @Test
    void mapsDegradedEngineAndSendsTokenAndCorrelationId() throws IOException {
        String url = start(200, "{\"service\":\"ai-engine\",\"status\":\"degraded\"}", 0);
        MDC.put("correlationId", "corr-12345678");
        ComponentHealth h = probe(url, "s3cret-token", Duration.ofSeconds(2)).check();
        assertThat(h.status()).isEqualTo(ComponentHealth.Status.DEGRADED);
        assertThat(h.required()).isFalse();
        assertThat(h.details()).containsEntry("httpStatus", 200).containsEntry("reported", "degraded");
        assertThat(lastToken.get()).isEqualTo("s3cret-token");
        assertThat(lastCorrelation.get()).isEqualTo("corr-12345678");
    }

    @Test
    void engineReporting503DownIsDown() throws IOException {
        String url = start(503, "{\"status\":\"down\"}", 0);
        assertThat(probe(url, "", Duration.ofSeconds(2)).check().status()).isEqualTo(ComponentHealth.Status.DOWN);
        assertThat(lastToken.get()).as("no token header when none configured").isNull();
    }

    @Test
    void unreachableEngineIsDownWithTypeOnly() {
        ComponentHealth h = probe("http://127.0.0.1:1", "", Duration.ofMillis(500)).check();
        assertThat(h.status()).isEqualTo(ComponentHealth.Status.DOWN);
        assertThat(h.details()).containsOnlyKeys("error");
        assertThat(h.details().get("error").toString()).doesNotContain("127.0.0.1");
    }

    @Test
    void slowEngineTimesOut() throws IOException {
        String url = start(200, "{\"status\":\"up\"}", 1500);
        ComponentHealth h = probe(url, "", Duration.ofMillis(200)).check();
        assertThat(h.status()).isEqualTo(ComponentHealth.Status.DOWN);
        assertThat(h.latencyMs()).isLessThan(1500);
    }

    @Test
    void tokenIsMaskedInToString() {
        assertThat(new RagzProperties.AiEngine("http://x/", "very-secret", null, null).toString())
            .doesNotContain("very-secret").contains("***").contains("baseUrl=http://x,");
    }
}
