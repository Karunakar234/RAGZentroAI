package ai.ragzentro.gateway.ai;

import java.io.IOException;
import java.io.InputStream;
import java.util.UUID;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import ai.ragzentro.gateway.security.TenantPrincipal;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;

import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Public model-gateway API. Each route maps to exactly one ai-engine route (an allow-list, not a
 * generic pass-through), inputs that form part of the upstream URL are validated here, and request
 * bodies are size-limited before anything is forwarded.
 */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "Models")
public class AiController {

    static final int MAX_BODY_BYTES = 1_048_576;  // 1 MiB

    private final AiEngineProxy proxy;

    public AiController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    /** Thrown for client errors detected before forwarding. */
    static class BadRequest extends RuntimeException {
        final HttpStatus status;

        BadRequest(HttpStatus status, String message) {
            super(message);
            this.status = status;
        }
    }

    private static byte[] readJsonBody(HttpServletRequest request) throws IOException {
        String type = request.getContentType();
        if (type == null || !MediaType.parseMediaType(type).isCompatibleWith(MediaType.APPLICATION_JSON)) {
            throw new BadRequest(HttpStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type must be application/json");
        }
        if (request.getContentLengthLong() > MAX_BODY_BYTES) {
            throw new BadRequest(HttpStatus.CONTENT_TOO_LARGE, "Request body exceeds " + MAX_BODY_BYTES + " bytes");
        }
        try (InputStream in = request.getInputStream()) {
            byte[] body = in.readNBytes(MAX_BODY_BYTES + 1);
            if (body.length > MAX_BODY_BYTES) {
                throw new BadRequest(HttpStatus.CONTENT_TOO_LARGE, "Request body exceeds " + MAX_BODY_BYTES + " bytes");
            }
            return body;
        }
    }

    @GetMapping("/models")
    @Operation(summary = "List models from every configured provider, with capabilities and provider status")
    public void models(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/models", null, principal.organizationId(), response);
    }

    @PostMapping("/chat/completions")
    @Operation(summary = "Chat completion. Set \"stream\": true for Server-Sent Events (start, delta, done, error)")
    public void chat(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                     HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/chat/completions", readJsonBody(request), principal.organizationId(), response);
    }

    @PostMapping("/embeddings")
    @Operation(summary = "Create embeddings")
    public void embeddings(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                           HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/embeddings", readJsonBody(request), principal.organizationId(), response);
    }

    @GetMapping("/providers")
    @Operation(summary = "List model providers (API keys are never returned)")
    public void providers(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/providers", null, principal.organizationId(), response);
    }

    @PostMapping("/providers")
    @Operation(summary = "Register a provider; the API key is encrypted at rest")
    public void createProvider(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                               HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/providers", readJsonBody(request), principal.organizationId(), response);
    }

    @DeleteMapping("/providers/{id}")
    @Operation(summary = "Delete a provider")
    public void deleteProvider(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                               HttpServletResponse response) throws IOException {
        UUID providerId;
        try {
            providerId = UUID.fromString(id);
        } catch (IllegalArgumentException e) {
            throw new BadRequest(HttpStatus.BAD_REQUEST, "Provider id must be a UUID");
        }
        proxy.forward("DELETE", "/v1/providers/" + providerId, null, principal.organizationId(), response);
    }

    @GetMapping("/usage/summary")
    @Operation(summary = "Token usage and cost per model (measured vs estimated is flagged)")
    public void usage(@AuthenticationPrincipal TenantPrincipal principal,
                      @RequestParam(name = "days", defaultValue = "30") int days,
                      HttpServletResponse response) throws IOException {
        if (days < 1 || days > 366) {
            throw new BadRequest(HttpStatus.BAD_REQUEST, "days must be between 1 and 366");
        }
        proxy.forward("GET", "/v1/usage/summary?days=" + days, null, principal.organizationId(), response);
    }

    @ExceptionHandler(BadRequest.class)
    ResponseEntity<ProblemDetail> badRequest(BadRequest e) {
        return ResponseEntity.status(e.status).body(ProblemDetail.forStatusAndDetail(e.status, e.getMessage()));
    }

    @ExceptionHandler(AiEngineProxy.EngineUnavailableException.class)
    ResponseEntity<ProblemDetail> engineDown() {
        ProblemDetail p = ProblemDetail.forStatusAndDetail(HttpStatus.BAD_GATEWAY,
            "The AI engine is not reachable. Try again shortly.");
        p.setTitle("AI engine unavailable");
        return ResponseEntity.status(HttpStatus.BAD_GATEWAY).body(p);
    }
}
