package ai.ragzentro.gateway.ai;

import java.io.IOException;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.Set;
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
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Memory (v0.13): the authenticated principal's own memories. The user is always the principal (sent as
 * X-Actor), never a request parameter, so nobody can read or change another user's memories.
 */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "Memory")
public class MemoryController {

    private static final Set<String> KINDS = Set.of("fact", "summary", "episode");
    private final AiEngineProxy proxy;

    public MemoryController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    @GetMapping("/memories")
    @Operation(summary = "Your memories (active; ?history=true includes replaced versions), searchable with ?q=")
    public void list(@AuthenticationPrincipal TenantPrincipal principal,
                     @RequestParam(name = "q", required = false) String q,
                     @RequestParam(name = "kind", required = false) String kind,
                     @RequestParam(name = "history", defaultValue = "false") boolean history,
                     HttpServletResponse response) throws IOException {
        StringBuilder query = new StringBuilder("?history=").append(history);
        if (q != null && !q.isBlank()) {
            if (q.length() > 200) {
                throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "q must be at most 200 characters");
            }
            query.append("&q=").append(URLEncoder.encode(q, StandardCharsets.UTF_8));
        }
        if (kind != null) {
            if (!KINDS.contains(kind)) {
                throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "kind must be fact, summary or episode");
            }
            query.append("&kind=").append(kind);
        }
        proxy.forwardAs("GET", "/v1/memories" + query, null, principal.organizationId(), principal.credential(),
            response);
    }

    @GetMapping("/memories/export")
    @Operation(summary = "Export all your memories (with history) and settings as JSON")
    public void export(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response)
            throws IOException {
        proxy.forwardAs("GET", "/v1/memories/export", null, principal.organizationId(), principal.credential(),
            response);
        response.setHeader("Content-Disposition", "attachment; filename=\"memories.json\"");
    }

    @PatchMapping("/memories/{id}")
    @Operation(summary = "Edit a memory ({\"content\"}); the old text is kept as history")
    public void edit(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     HttpServletRequest request, HttpServletResponse response) throws IOException {
        UUID memory = KnowledgeController.uuid(id, "Memory id");
        proxy.forwardAs("PATCH", "/v1/memories/" + memory, AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @DeleteMapping("/memories/{id}")
    @Operation(summary = "Delete a memory and its earlier versions (hard delete)")
    public void delete(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletResponse response) throws IOException {
        UUID memory = KnowledgeController.uuid(id, "Memory id");
        proxy.forwardAs("DELETE", "/v1/memories/" + memory, null, principal.organizationId(),
            principal.credential(), response);
    }

    @DeleteMapping("/memories")
    @Operation(summary = "Delete all your memories (hard delete)")
    public void deleteAll(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response)
            throws IOException {
        proxy.forwardAs("DELETE", "/v1/memories", null, principal.organizationId(), principal.credential(), response);
    }

    @GetMapping("/memory-settings")
    @Operation(summary = "Whether memory is paused (nothing written) and whether memories are recalled")
    public void settings(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response)
            throws IOException {
        proxy.forwardAs("GET", "/v1/memory-settings", null, principal.organizationId(), principal.credential(),
            response);
    }

    @PutMapping("/memory-settings")
    @Operation(summary = "Pause or resume memory, or switch recall off ({\"paused\": bool, \"recall\": bool})")
    public void saveSettings(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                             HttpServletResponse response) throws IOException {
        proxy.forwardAs("PUT", "/v1/memory-settings", AiController.readJsonBody(request), principal.organizationId(),
            principal.credential(), response);
    }
}
