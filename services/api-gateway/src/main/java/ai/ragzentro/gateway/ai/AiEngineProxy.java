package ai.ragzentro.gateway.ai;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.util.Map;
import java.util.UUID;

import jakarta.servlet.http.HttpServletResponse;

import ai.ragzentro.gateway.config.RagzProperties;
import ai.ragzentro.gateway.web.CorrelationIdFilter;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.stereotype.Component;

/**
 * Forwards an authorized request to the ai-engine and streams the response back unchanged.
 *
 * <p>Only headers the gateway controls are sent: the internal service token, the organization of the
 * AUTHENTICATED principal (never a client-supplied value) and the correlation ID. The caller's
 * Authorization header is never forwarded. Response bytes are flushed as they arrive, so Server-Sent
 * Events reach the browser token by token.
 */
@Component
public class AiEngineProxy {

    private static final Logger LOG = LoggerFactory.getLogger(AiEngineProxy.class);
    private static final int BUFFER = 8192;

    private final RagzProperties.AiEngine config;
    private final HttpClient http;

    public AiEngineProxy(RagzProperties props) {
        this.config = props.aiEngine();
        this.http = HttpClient.newBuilder()
            .connectTimeout(config.timeout())
            .followRedirects(HttpClient.Redirect.NEVER)
            .version(HttpClient.Version.HTTP_1_1)
            .build();
    }

    /** Thrown when the ai-engine cannot be reached; mapped to 502 by the controller. */
    public static class EngineUnavailableException extends RuntimeException {
        EngineUnavailableException(Throwable cause) {
            super("ai-engine unavailable", cause);
        }
    }

    public void forward(String method, String enginePath, byte[] body, UUID organizationId, HttpServletResponse out)
            throws IOException {
        forwardAs(method, enginePath, body, organizationId, null, out);
    }

    /**
     * Like {@link #forward} and also names the authenticated actor (a credential label, never a secret) in
     * {@code X-Actor}, for audit records such as who approved an agent action.
     */
    public void forwardAs(String method, String enginePath, byte[] body, UUID organizationId, String actor,
                          HttpServletResponse out) throws IOException {
        boolean hasBody = body != null && body.length > 0;
        forward(method, enginePath,
            hasBody ? HttpRequest.BodyPublishers.ofByteArray(body) : HttpRequest.BodyPublishers.noBody(),
            hasBody ? "application/json" : null, organizationId, actor, out);
    }

    /**
     * Streams a raw request body (an upload) to the ai-engine without buffering it in memory.
     * {@code length} must be the exact byte count (the client's Content-Length, which the servlet
     * container enforces).
     */
    public void forwardStream(String enginePath, InputStream body, long length, UUID organizationId,
                              HttpServletResponse out) throws IOException {
        HttpRequest.BodyPublisher publisher = HttpRequest.BodyPublishers.fromPublisher(
            HttpRequest.BodyPublishers.ofInputStream(() -> body), length);
        forward("POST", enginePath, publisher, "application/octet-stream", organizationId, null, out);
    }

    /**
     * Forwards a JSON body plus a fixed set of extra request headers the caller already validated
     * (used for the MCP protocol headers). Never pass authentication headers here.
     */
    public void forwardWithHeaders(String enginePath, byte[] body, UUID organizationId, Map<String, String> headers,
                                   HttpServletResponse out) throws IOException {
        forward("POST", enginePath, HttpRequest.BodyPublishers.ofByteArray(body), "application/json", organizationId,
            null, headers, out);
    }

    private void forward(String method, String enginePath, HttpRequest.BodyPublisher publisher, String contentType,
                         UUID organizationId, String actor, HttpServletResponse out) throws IOException {
        forward(method, enginePath, publisher, contentType, organizationId, actor, Map.of(), out);
    }

    private void forward(String method, String enginePath, HttpRequest.BodyPublisher publisher, String contentType,
                         UUID organizationId, String actor, Map<String, String> extra, HttpServletResponse out)
            throws IOException {
        HttpRequest.Builder req = HttpRequest.newBuilder(URI.create(config.baseUrl() + enginePath))
            .timeout(config.requestTimeout())
            .header("Accept", "application/json, text/event-stream")
            .header("X-Organization-ID", organizationId.toString())
            .method(method, publisher);
        extra.forEach(req::header);
        if (contentType != null) {
            req.header("Content-Type", contentType);
        }
        if (actor != null) {
            req.header("X-Actor", actor);
        }
        String correlationId = MDC.get(CorrelationIdFilter.MDC_KEY);
        if (correlationId != null) {
            req.header(CorrelationIdFilter.HEADER, correlationId);
        }
        if (!config.internalToken().isBlank()) {
            req.header("X-Internal-Token", config.internalToken());
        }

        HttpResponse<InputStream> res;
        try {
            res = http.send(req.build(), HttpResponse.BodyHandlers.ofInputStream());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new EngineUnavailableException(e);
        } catch (IOException e) {
            throw new EngineUnavailableException(e);
        }

        out.setStatus(res.statusCode());
        res.headers().firstValue("Content-Type").ifPresent(out::setContentType);
        out.setHeader("Cache-Control", "no-store");
        if (res.headers().firstValue("Content-Type").map(t -> t.startsWith("text/event-stream")).orElse(false)) {
            out.setHeader("X-Accel-Buffering", "no");  // tell reverse proxies not to buffer SSE
        }
        try (InputStream in = res.body()) {
            OutputStream os = out.getOutputStream();
            byte[] buffer = new byte[BUFFER];
            int n;
            while ((n = in.read(buffer)) != -1) {
                os.write(buffer, 0, n);
                os.flush();  // forward each chunk immediately (streaming)
            }
        } catch (IOException e) {
            // Usually the client disconnected mid-stream; closing `in` cancels the upstream request.
            LOG.debug("stream ended early: {}", e.getClass().getSimpleName());
        }
    }
}
