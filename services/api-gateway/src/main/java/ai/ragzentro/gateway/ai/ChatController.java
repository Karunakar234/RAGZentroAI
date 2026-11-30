package ai.ragzentro.gateway.ai;

import java.io.IOException;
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

/** Conversational RAG (v0.4): chat over a knowledge base and saved conversations. Allow-listed routes. */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "Chat")
public class ChatController {

    private final AiEngineProxy proxy;

    public ChatController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    @PostMapping("/knowledge-bases/{id}/chat")
    @Operation(summary = "Ask a question about a knowledge base. Server-Sent Events by default: retrieval "
        + "(sources), start, delta, done (status, citations) or error. Set \"stream\": false for one JSON result")
    public void chat(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     HttpServletRequest request, HttpServletResponse response) throws IOException {
        UUID kb = KnowledgeController.uuid(id, "Knowledge base id");
        // the principal names the user whose memories are used and written (v0.13)
        proxy.forwardAs("POST", "/v1/knowledge-bases/" + kb + "/chat", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @GetMapping("/conversations")
    @Operation(summary = "List conversations, most recent first, optionally for one knowledge base")
    public void list(@AuthenticationPrincipal TenantPrincipal principal,
                     @RequestParam(name = "knowledge_base_id", required = false) String knowledgeBaseId,
                     @RequestParam(name = "limit", defaultValue = "50") int limit,
                     HttpServletResponse response) throws IOException {
        if (limit < 1 || limit > 200) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "limit must be 1-200");
        }
        String query = "?limit=" + limit;
        if (knowledgeBaseId != null) {
            query += "&knowledge_base_id=" + KnowledgeController.uuid(knowledgeBaseId, "knowledge_base_id");
        }
        proxy.forward("GET", "/v1/conversations" + query, null, principal.organizationId(), response);
    }

    @GetMapping("/conversations/{id}")
    @Operation(summary = "A conversation with its messages, standalone queries and citations")
    public void get(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                    HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/conversations/" + KnowledgeController.uuid(id, "Conversation id"), null,
            principal.organizationId(), response);
    }

    @PatchMapping("/conversations/{id}")
    @Operation(summary = "Rename a conversation ({\"title\": \"...\"})")
    public void rename(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("PATCH", "/v1/conversations/" + KnowledgeController.uuid(id, "Conversation id"),
            AiController.readJsonBody(request), principal.organizationId(), response);
    }

    @GetMapping("/conversations/{id}/export")
    @Operation(summary = "Download a conversation as Markdown (default) or JSON, with each answer's sources")
    public void export(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       @RequestParam(name = "format", defaultValue = "markdown") String format,
                       HttpServletResponse response) throws IOException {
        UUID conversation = KnowledgeController.uuid(id, "Conversation id");
        if (!format.equals("markdown") && !format.equals("json")) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "format must be markdown or json");
        }
        response.setHeader("Content-Disposition", "attachment; filename=\"conversation-" + conversation + "."
            + (format.equals("json") ? "json" : "md") + "\"");
        proxy.forward("GET", "/v1/conversations/" + conversation + "/export?format=" + format, null,
            principal.organizationId(), response);
    }

    @DeleteMapping("/conversations/{id}")
    @Operation(summary = "Delete a conversation and its messages")
    public void delete(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletResponse response) throws IOException {
        proxy.forward("DELETE", "/v1/conversations/" + KnowledgeController.uuid(id, "Conversation id"), null,
            principal.organizationId(), response);
    }
}
