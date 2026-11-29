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
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** Knowledge graph (v0.9): entities, relations with their source passages, and topic summaries. */
@RestController
@RequestMapping("/api/v1/knowledge-bases/{id}/graph")
@Tag(name = "Knowledge graph")
public class GraphController {

    private final AiEngineProxy proxy;

    public GraphController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    private static String base(String id) {
        return "/v1/knowledge-bases/" + KnowledgeController.uuid(id, "Knowledge base id") + "/graph";
    }

    @GetMapping
    @Operation(summary = "Graph size: entities, relations, topic summaries and per-document extraction status")
    public void stats(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                      HttpServletResponse response) throws IOException {
        proxy.forward("GET", base(id), null, principal.organizationId(), response);
    }

    @GetMapping("/entities")
    @Operation(summary = "Entities, most connected first, optionally filtered by name")
    public void entities(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                         @RequestParam(name = "q", required = false) String q,
                         @RequestParam(name = "limit", defaultValue = "100") int limit,
                         HttpServletResponse response) throws IOException {
        if (limit < 1 || limit > 500) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "limit must be 1-500");
        }
        String query = "?limit=" + limit;
        if (q != null && !q.isBlank()) {
            if (q.length() > 200) {
                throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "q must be at most 200 characters");
            }
            query += "&q=" + URLEncoder.encode(q, StandardCharsets.UTF_8);
        }
        proxy.forward("GET", base(id) + "/entities" + query, null, principal.organizationId(), response);
    }

    @GetMapping("/entities/{entityId}")
    @Operation(summary = "An entity with its relations (each with the passages stating it) and its mentions")
    public void entity(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       @PathVariable("entityId") String entityId, HttpServletResponse response) throws IOException {
        UUID entity = KnowledgeController.uuid(entityId, "Entity id");
        proxy.forward("GET", base(id) + "/entities/" + entity, null, principal.organizationId(), response);
    }

    @GetMapping("/communities")
    @Operation(summary = "Topic summaries (communities of related entities), each with the passages it cites")
    public void communities(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                            HttpServletResponse response) throws IOException {
        proxy.forward("GET", base(id) + "/communities", null, principal.organizationId(), response);
    }

    @PostMapping("/communities")
    @Operation(summary = "Rebuild the topic summaries with the graph model (or {\"model\": ...})")
    public void build(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                      HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("POST", base(id) + "/communities", AiController.readJsonBody(request),
            principal.organizationId(), response);
    }
}
