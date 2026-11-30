package ai.ragzentro.gateway.ai;

import java.io.IOException;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import ai.ragzentro.gateway.security.TenantPrincipal;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;

import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Prompt library (v0.15): versioned {@code {{variable}}} templates per organization, usable as the message of
 * a chat or agent run ({@code "prompt": {"id", "version", "variables"}}). Versions record the principal.
 */
@RestController
@RequestMapping("/api/v1/prompts")
@Tag(name = "Prompts")
public class PromptController {

    private final AiEngineProxy proxy;

    public PromptController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    @GetMapping
    @Operation(summary = "List prompts with their latest version, optionally searched by name or description")
    public void list(@AuthenticationPrincipal TenantPrincipal principal,
                     @RequestParam(name = "q", required = false) String q,
                     @RequestParam(name = "limit", defaultValue = "100") int limit,
                     HttpServletResponse response) throws IOException {
        if (limit < 1 || limit > 200) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "limit must be 1-200");
        }
        if (q != null && q.length() > 100) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "q is at most 100 characters");
        }
        String query = "?limit=" + limit + (q == null || q.isBlank() ? "" : "&q=" + URLEncoder.encode(q, StandardCharsets.UTF_8));
        proxy.forward("GET", "/v1/prompts" + query, null, principal.organizationId(), response);
    }

    @PostMapping
    @Operation(summary = "Create a prompt (version 1): name, description, template with {{variables}}, note")
    public void create(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                       HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/prompts", AiController.readJsonBody(request), principal.organizationId(),
            principal.credential(), response);
    }

    @GetMapping("/{id}")
    @Operation(summary = "A prompt with all its versions")
    public void get(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                    HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/prompts/" + uuid(id), null, principal.organizationId(), response);
    }

    @PostMapping("/{id}/versions")
    @Operation(summary = "Save a new version (template, note); earlier versions stay usable")
    public void addVersion(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                           HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/prompts/" + uuid(id) + "/versions", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @PatchMapping("/{id}")
    @Operation(summary = "Rename a prompt or change its description")
    public void update(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("PATCH", "/v1/prompts/" + uuid(id), AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @PostMapping("/{id}/render")
    @Operation(summary = "Preview a prompt rendered with values ({\"variables\": {...}, \"version\": n})")
    public void render(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/prompts/" + uuid(id) + "/render", AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @DeleteMapping("/{id}")
    @Operation(summary = "Delete a prompt and all its versions")
    public void delete(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletResponse response) throws IOException {
        proxy.forward("DELETE", "/v1/prompts/" + uuid(id), null, principal.organizationId(), response);
    }

    private static UUID uuid(String id) {
        return KnowledgeController.uuid(id, "Prompt id");
    }
}
