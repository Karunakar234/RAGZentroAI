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
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Agentic RAG (v0.8): budgeted agent runs over a knowledge base, their stored history, and human approval
 * of side-effecting actions. Allow-listed routes; the organization always comes from the principal.
 */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "Agents")
public class AgentController {

    private final AiEngineProxy proxy;

    public AgentController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    @PostMapping("/knowledge-bases/{id}/agent-runs")
    @Operation(summary = "Start an agent run. Server-Sent Events by default: run, step (one per action), "
        + "approval (when an action needs a person), answer, done (the run with its usage). "
        + "Set \"stream\": false for one JSON result")
    public void start(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                      HttpServletRequest request, HttpServletResponse response) throws IOException {
        UUID kb = KnowledgeController.uuid(id, "Knowledge base id");
        // the principal names the user whose memories are used and written (v0.13)
        proxy.forwardAs("POST", "/v1/knowledge-bases/" + kb + "/agent-runs", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @GetMapping("/agent-runs")
    @Operation(summary = "List agent runs, most recent first, optionally for one knowledge base")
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
        proxy.forward("GET", "/v1/agent-runs" + query, null, principal.organizationId(), response);
    }

    @GetMapping("/agent-runs/{id}")
    @Operation(summary = "An agent run with its steps (tool, input, observation), usage, approvals and answer")
    public void get(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                    HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/agent-runs/" + KnowledgeController.uuid(id, "Run id"), null,
            principal.organizationId(), response);
    }

    @PostMapping("/agent-runs/{id}/approvals/{approvalId}")
    @Operation(summary = "Approve or deny the pending action of a run ({\"approve\": true|false}); the run "
        + "then continues. The decision is recorded with the caller's credential label")
    public void decide(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       @PathVariable("approvalId") String approvalId, HttpServletRequest request,
                       HttpServletResponse response) throws IOException {
        UUID run = KnowledgeController.uuid(id, "Run id");
        UUID approval = KnowledgeController.uuid(approvalId, "Approval id");
        proxy.forwardAs("POST", "/v1/agent-runs/" + run + "/approvals/" + approval,
            AiController.readJsonBody(request), principal.organizationId(), principal.credential(), response);
    }

    @DeleteMapping("/agent-runs/{id}")
    @Operation(summary = "Delete an agent run and its history")
    public void delete(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletResponse response) throws IOException {
        proxy.forward("DELETE", "/v1/agent-runs/" + KnowledgeController.uuid(id, "Run id"), null,
            principal.organizationId(), response);
    }
}
