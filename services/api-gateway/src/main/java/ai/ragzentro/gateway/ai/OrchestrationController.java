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
 * Multi-agent orchestration (v0.14): a supervisor plans a task for specialist agents (researcher, analyst,
 * operator) under shared budgets. Allow-listed routes; the organization and the actor come from the principal.
 */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "Multi-agent")
public class OrchestrationController {

    private final AiEngineProxy proxy;

    public OrchestrationController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    @PostMapping("/knowledge-bases/{id}/orchestrations")
    @Operation(summary = "Start a multi-agent run. Server-Sent Events: orchestration, plan, agent, step, "
        + "approval, verifier, answer (with the agent behind each citation), done. Set \"review_plan\": true "
        + "to stop after planning")
    public void start(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                      HttpServletRequest request, HttpServletResponse response) throws IOException {
        UUID kb = KnowledgeController.uuid(id, "Knowledge base id");
        proxy.forwardAs("POST", "/v1/knowledge-bases/" + kb + "/orchestrations", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @GetMapping("/orchestrations")
    @Operation(summary = "List multi-agent runs, most recent first, optionally for one knowledge base")
    public void list(@AuthenticationPrincipal TenantPrincipal principal,
                     @RequestParam(name = "knowledge_base_id", required = false) String knowledgeBaseId,
                     @RequestParam(name = "limit", defaultValue = "20") int limit,
                     HttpServletResponse response) throws IOException {
        if (limit < 1 || limit > 100) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "limit must be 1-100");
        }
        String query = "?limit=" + limit;
        if (knowledgeBaseId != null) {
            query += "&knowledge_base_id=" + KnowledgeController.uuid(knowledgeBaseId, "knowledge_base_id");
        }
        proxy.forward("GET", "/v1/orchestrations" + query, null, principal.organizationId(), response);
    }

    @GetMapping("/orchestrations/{id}")
    @Operation(summary = "The execution tree: plan, usage, answer and every agent with its steps")
    public void get(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                    HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/orchestrations/" + uuid(id), null, principal.organizationId(), response);
    }

    @PostMapping("/orchestrations/{id}/plan")
    @Operation(summary = "Approve the plan as it is ({}) or replace it ({\"steps\": [{\"role\", \"task\"}]}); "
        + "the run then starts")
    public void plan(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/orchestrations/" + uuid(id) + "/plan", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @PostMapping("/orchestrations/{id}/approvals/{approvalId}")
    @Operation(summary = "Approve or deny the paused action of one agent; the whole run then continues")
    public void decide(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       @PathVariable("approvalId") String approvalId, HttpServletRequest request,
                       HttpServletResponse response) throws IOException {
        UUID approval = KnowledgeController.uuid(approvalId, "Approval id");
        proxy.forwardAs("POST", "/v1/orchestrations/" + uuid(id) + "/approvals/" + approval,
            AiController.readJsonBody(request), principal.organizationId(), principal.credential(), response);
    }

    @PostMapping("/orchestrations/{id}/resume")
    @Operation(summary = "Continue a run that was interrupted (e.g. by a restart); finished steps are kept")
    public void resume(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/orchestrations/" + uuid(id) + "/resume", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @PostMapping("/orchestrations/{id}/stop")
    @Operation(summary = "Stop a run before its next step")
    public void stop(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/orchestrations/" + uuid(id) + "/stop", null, principal.organizationId(), response);
    }

    @DeleteMapping("/orchestrations/{id}")
    @Operation(summary = "Delete a multi-agent run with all its agents' history")
    public void delete(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletResponse response) throws IOException {
        proxy.forward("DELETE", "/v1/orchestrations/" + uuid(id), null, principal.organizationId(), response);
    }

    private static UUID uuid(String id) {
        return KnowledgeController.uuid(id, "Orchestration id");
    }
}
