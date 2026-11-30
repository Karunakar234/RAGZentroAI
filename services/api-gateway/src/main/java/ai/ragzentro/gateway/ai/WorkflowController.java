package ai.ragzentro.gateway.ai;

import java.io.IOException;
import java.util.Map;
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
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Visual workflows (v0.16): drafts and immutable published versions, background runs with approvals, schedules and
 * signed webhooks. Allow-listed routes; the organization and the actor always come from the principal.
 */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "Workflows")
public class WorkflowController {

    private final AiEngineProxy proxy;

    public WorkflowController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    @GetMapping("/workflow-templates")
    @Operation(summary = "Ready-made workflows (document Q&A, research report, data question, triage with approval)")
    public void templates(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/workflow-templates", null, principal.organizationId(), response);
    }

    @GetMapping("/workflows")
    @Operation(summary = "List workflows with their latest published version and last run status")
    public void list(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/workflows", null, principal.organizationId(), response);
    }

    @PostMapping("/workflows")
    @Operation(summary = "Create a workflow (empty, from a graph, or from a template with a knowledge base and model)")
    public void create(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                       HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/workflows", AiController.readJsonBody(request), principal.organizationId(),
            principal.credential(), response);
    }

    @GetMapping("/workflows/{id}")
    @Operation(summary = "A workflow with its draft, validation problems, versions and triggers")
    public void get(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                    HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/workflows/" + wf(id), null, principal.organizationId(), response);
    }

    @PatchMapping("/workflows/{id}")
    @Operation(summary = "Rename a workflow or change its description")
    public void update(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("PATCH", "/v1/workflows/" + wf(id), AiController.readJsonBody(request), principal.organizationId(), response);
    }

    @DeleteMapping("/workflows/{id}")
    @Operation(summary = "Delete a workflow with its versions, runs and triggers")
    public void delete(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletResponse response) throws IOException {
        proxy.forward("DELETE", "/v1/workflows/" + wf(id), null, principal.organizationId(), response);
    }

    @PostMapping("/workflows/{id}/validate")
    @Operation(summary = "Check a graph without saving it ({\"graph\": ...}); returns every problem by node")
    public void validate(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                         HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/workflows/" + wf(id) + "/validate", AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @PutMapping("/workflows/{id}/draft")
    @Operation(summary = "Save the draft graph (problems are returned; only a valid draft can be published)")
    public void saveDraft(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                          HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forwardAs("PUT", "/v1/workflows/" + wf(id) + "/draft", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @PostMapping("/workflows/{id}/publish")
    @Operation(summary = "Publish the draft as an immutable version ({\"note\": ...})")
    public void publish(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                        HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/workflows/" + wf(id) + "/publish", AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @GetMapping("/workflows/{id}/versions/{version}")
    @Operation(summary = "One version with its graph")
    public void version(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                        @PathVariable("version") int version, HttpServletResponse response) throws IOException {
        if (version < 1) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "version must be >= 1");
        }
        proxy.forward("GET", "/v1/workflows/" + wf(id) + "/versions/" + version, null, principal.organizationId(), response);
    }

    @GetMapping("/workflows/{id}/diff")
    @Operation(summary = "What changed between two versions (nodes and connections)")
    public void diff(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     @RequestParam("from") int from, @RequestParam("to") int to,
                     HttpServletResponse response) throws IOException {
        if (from < 1 || to < 1) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "versions must be >= 1");
        }
        proxy.forward("GET", "/v1/workflows/" + wf(id) + "/diff?from=" + from + "&to=" + to, null,
            principal.organizationId(), response);
    }

    @PostMapping("/workflows/{id}/rollback")
    @Operation(summary = "Copy an earlier version into the draft ({\"version\": n})")
    public void rollback(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                         HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/workflows/" + wf(id) + "/rollback", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @PostMapping("/workflows/{id}/runs")
    @Operation(summary = "Start a run in the background ({\"input\", \"budgets\", \"test\": true runs the draft}); "
        + "poll GET /workflow-runs/{id}")
    public void run(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                    HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/workflows/" + wf(id) + "/runs", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @GetMapping("/workflow-runs")
    @Operation(summary = "Recent runs, optionally of one workflow")
    public void runs(@AuthenticationPrincipal TenantPrincipal principal,
                     @RequestParam(name = "workflow_id", required = false) String workflowId,
                     @RequestParam(name = "limit", defaultValue = "50") int limit,
                     HttpServletResponse response) throws IOException {
        if (limit < 1 || limit > 200) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "limit must be 1-200");
        }
        String query = "?limit=" + limit + (workflowId == null ? "" : "&workflow_id=" + wf(workflowId));
        proxy.forward("GET", "/v1/workflow-runs" + query, null, principal.organizationId(), response);
    }

    @GetMapping("/workflow-runs/{id}")
    @Operation(summary = "A run with its graph, every node's step (status, output, usage, timing) and approvals")
    public void getRun(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/workflow-runs/" + run(id), null, principal.organizationId(), response);
    }

    @PostMapping("/workflow-runs/{id}/stop")
    @Operation(summary = "Stop a run before its next node")
    public void stop(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/workflow-runs/" + run(id) + "/stop", null, principal.organizationId(), response);
    }

    @PostMapping("/workflow-runs/{id}/approvals/{approvalId}")
    @Operation(summary = "Approve or deny a paused node ({\"approve\": true|false}); the run then continues in the background")
    public void decide(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       @PathVariable("approvalId") String approvalId, HttpServletRequest request,
                       HttpServletResponse response) throws IOException {
        UUID approval = KnowledgeController.uuid(approvalId, "Approval id");
        proxy.forwardAs("POST", "/v1/workflow-runs/" + run(id) + "/approvals/" + approval,
            AiController.readJsonBody(request), principal.organizationId(), principal.credential(), response);
    }

    @GetMapping("/workflows/{id}/triggers")
    @Operation(summary = "Schedules and webhooks of a workflow (webhook secrets are never listed)")
    public void triggers(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                         HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/workflows/" + wf(id) + "/triggers", null, principal.organizationId(), response);
    }

    @PostMapping("/workflows/{id}/triggers")
    @Operation(summary = "Add a schedule ({\"kind\": \"schedule\", \"cron\": \"0 9 * * 1-5\"}, UTC, at most every 5 minutes) "
        + "or a webhook ({\"kind\": \"webhook\"}; the signing secret is returned once)")
    public void addTrigger(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                           HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/workflows/" + wf(id) + "/triggers", AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @PatchMapping("/workflow-triggers/{id}")
    @Operation(summary = "Turn a trigger on or off ({\"enabled\": bool})")
    public void setTrigger(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                           HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("PATCH", "/v1/workflow-triggers/" + KnowledgeController.uuid(id, "Trigger id"),
            AiController.readJsonBody(request), principal.organizationId(), response);
    }

    @DeleteMapping("/workflow-triggers/{id}")
    @Operation(summary = "Delete a trigger")
    public void deleteTrigger(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                              HttpServletResponse response) throws IOException {
        proxy.forward("DELETE", "/v1/workflow-triggers/" + KnowledgeController.uuid(id, "Trigger id"), null,
            principal.organizationId(), response);
    }

    /**
     * Signed webhooks are the only unauthenticated route. The organization in the URL is a hint for the lookup; the
     * ai-engine starts a run only when the HMAC signature verifies with that trigger's secret (and is not a replay).
     */
    @PostMapping("/hooks/{organizationId}/{triggerId}")
    @Operation(summary = "Webhook trigger (public). Headers: X-Ragz-Timestamp (unix seconds, within 5 minutes) and "
        + "X-Ragz-Signature: sha256=<hex HMAC-SHA256(secret, timestamp + \".\" + body)>. Body: a JSON object (the run input)")
    public void hook(@PathVariable("organizationId") String organizationId, @PathVariable("triggerId") String triggerId,
                     HttpServletRequest request, HttpServletResponse response) throws IOException {
        UUID org = KnowledgeController.uuid(organizationId, "Organization id");
        UUID trigger = KnowledgeController.uuid(triggerId, "Trigger id");
        String timestamp = request.getHeader("X-Ragz-Timestamp");
        String signature = request.getHeader("X-Ragz-Signature");
        if (timestamp == null || signature == null || timestamp.length() > 20 || signature.length() > 100) {
            throw new AiController.BadRequest(HttpStatus.UNAUTHORIZED, "Missing or invalid webhook signature");
        }
        proxy.forwardWithHeaders("/v1/hooks/" + trigger, AiController.readJsonBody(request), org,
            Map.of("X-Ragz-Timestamp", timestamp, "X-Ragz-Signature", signature), response);
    }

    private static UUID wf(String id) {
        return KnowledgeController.uuid(id, "Workflow id");
    }

    private static UUID run(String id) {
        return KnowledgeController.uuid(id, "Run id");
    }
}
