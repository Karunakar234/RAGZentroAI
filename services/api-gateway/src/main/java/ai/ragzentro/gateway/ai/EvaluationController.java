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

/**
 * Evaluation and optimization studio (v0.17): versioned datasets, background experiments comparing configurations,
 * approval-gated promotions with rollback, and regression gates. Allow-listed routes; the organization and the actor
 * always come from the principal.
 */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "Evaluation")
public class EvaluationController {

    private final AiEngineProxy proxy;

    public EvaluationController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    @GetMapping("/eval-metrics")
    @Operation(summary = "The metrics experiments report, with descriptions and direction")
    public void metrics(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/eval-metrics", null, principal.organizationId(), response);
    }

    // ------------------------------------------------------------------ datasets
    @GetMapping("/eval-datasets")
    @Operation(summary = "List evaluation datasets with their latest version and question count")
    public void datasets(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/eval-datasets", null, principal.organizationId(), response);
    }

    @PostMapping("/eval-datasets")
    @Operation(summary = "Create a dataset from cases, an import ({\"import\": {\"format\": \"csv\"|\"json\", \"text\": …}}) "
        + "or conversations ({\"conversation_ids\": […]})")
    public void createDataset(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                              HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/eval-datasets", AiController.readJsonBody(request), principal.organizationId(),
            principal.credential(), response);
    }

    @GetMapping("/eval-datasets/{id}")
    @Operation(summary = "A dataset with its latest version's questions and all versions")
    public void dataset(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                        HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/eval-datasets/" + ds(id), null, principal.organizationId(), response);
    }

    @GetMapping("/eval-datasets/{id}/versions/{version}")
    @Operation(summary = "A dataset version's questions (versions are immutable)")
    public void version(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                        @PathVariable("version") int version, HttpServletResponse response) throws IOException {
        if (version < 1) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "version must be at least 1");
        }
        proxy.forward("GET", "/v1/eval-datasets/" + ds(id) + "/versions/" + version, null, principal.organizationId(), response);
    }

    @PostMapping("/eval-datasets/{id}/versions")
    @Operation(summary = "Add a new version (cases, an import or conversations) with an optional note")
    public void addVersion(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                           HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/eval-datasets/" + ds(id) + "/versions", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @PatchMapping("/eval-datasets/{id}")
    @Operation(summary = "Rename a dataset or change its description")
    public void updateDataset(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                              HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("PATCH", "/v1/eval-datasets/" + ds(id), AiController.readJsonBody(request), principal.organizationId(), response);
    }

    @DeleteMapping("/eval-datasets/{id}")
    @Operation(summary = "Delete a dataset with its versions, experiments and gates")
    public void deleteDataset(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                              HttpServletResponse response) throws IOException {
        proxy.forward("DELETE", "/v1/eval-datasets/" + ds(id), null, principal.organizationId(), response);
    }

    // ------------------------------------------------------------------ experiments
    @GetMapping("/eval-experiments")
    @Operation(summary = "List experiments (optionally of one dataset)")
    public void experiments(@AuthenticationPrincipal TenantPrincipal principal,
                            @RequestParam(name = "dataset_id", required = false) String datasetId,
                            HttpServletResponse response) throws IOException {
        String query = datasetId == null ? "" : "?dataset_id=" + ds(datasetId);
        proxy.forward("GET", "/v1/eval-experiments" + query, null, principal.organizationId(), response);
    }

    @PostMapping("/eval-experiments")
    @Operation(summary = "Run a dataset against 1-4 configurations in the background (RAG settings, prompt version or a "
        + "published workflow version), optionally with an LLM judge, under shared budgets")
    public void createExperiment(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                                 HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/eval-experiments", AiController.readJsonBody(request), principal.organizationId(),
            principal.credential(), response);
    }

    @GetMapping("/eval-experiments/{id}")
    @Operation(summary = "An experiment with its summary (metrics per configuration, paired comparisons with p-values, "
        + "suggestion, gate verdict) and every question's result")
    public void experiment(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                           HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/eval-experiments/" + exp(id), null, principal.organizationId(), response);
    }

    @PostMapping("/eval-experiments/{id}/stop")
    @Operation(summary = "Stop an experiment before its next question")
    public void stop(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/eval-experiments/" + exp(id) + "/stop", null, principal.organizationId(), response);
    }

    @PostMapping("/eval-experiments/{id}/promotions")
    @Operation(summary = "Request promoting a configuration to its knowledge base's defaults ({\"config_index\": 1}); "
        + "nothing changes until the promotion is approved")
    public void promote(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                        HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/eval-experiments/" + exp(id) + "/promotions", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    // ------------------------------------------------------------------ promotions
    @GetMapping("/eval-promotions")
    @Operation(summary = "Promotion history (optionally of one knowledge base)")
    public void promotions(@AuthenticationPrincipal TenantPrincipal principal,
                           @RequestParam(name = "knowledge_base_id", required = false) String kbId,
                           HttpServletResponse response) throws IOException {
        String query = kbId == null ? "" : "?knowledge_base_id=" + KnowledgeController.uuid(kbId, "Knowledge base id");
        proxy.forward("GET", "/v1/eval-promotions" + query, null, principal.organizationId(), response);
    }

    @PostMapping("/eval-promotions/{id}/decision")
    @Operation(summary = "Approve (apply the settings, remembering the previous ones) or deny a pending promotion "
        + "({\"approve\": true|false})")
    public void decide(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/eval-promotions/" + promo(id) + "/decision", AiController.readJsonBody(request),
            principal.organizationId(), principal.credential(), response);
    }

    @PostMapping("/eval-promotions/{id}/rollback")
    @Operation(summary = "Restore the settings the knowledge base's most recent approved promotion replaced")
    public void rollback(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                         HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/eval-promotions/" + promo(id) + "/rollback", null, principal.organizationId(),
            principal.credential(), response);
    }

    // ------------------------------------------------------------------ gates
    @GetMapping("/eval-gates")
    @Operation(summary = "Regression gates with their last verdict")
    public void gates(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/eval-gates", null, principal.organizationId(), response);
    }

    @PostMapping("/eval-gates")
    @Operation(summary = "Create a gate: a dataset, one configuration, metric thresholds (minimums; maximums for latency, "
        + "tokens and cost) and an optional cron schedule (UTC, at most every 5 minutes)")
    public void createGate(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                           HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/eval-gates", AiController.readJsonBody(request), principal.organizationId(),
            principal.credential(), response);
    }

    @GetMapping("/eval-gates/{id}")
    @Operation(summary = "A gate with its last experiment and verdict (passed, failures)")
    public void gate(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/eval-gates/" + gt(id), null, principal.organizationId(), response);
    }

    @PatchMapping("/eval-gates/{id}")
    @Operation(summary = "Change a gate's thresholds or schedule, or turn it on or off")
    public void updateGate(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                           HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("PATCH", "/v1/eval-gates/" + gt(id), AiController.readJsonBody(request), principal.organizationId(), response);
    }

    @DeleteMapping("/eval-gates/{id}")
    @Operation(summary = "Delete a gate")
    public void deleteGate(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                           HttpServletResponse response) throws IOException {
        proxy.forward("DELETE", "/v1/eval-gates/" + gt(id), null, principal.organizationId(), response);
    }

    @PostMapping("/eval-gates/{id}/runs")
    @Operation(summary = "Run a gate now (for CI: poll the returned experiment until it completes, then read "
        + "summary.gate.passed)")
    public void runGate(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                        HttpServletResponse response) throws IOException {
        proxy.forwardAs("POST", "/v1/eval-gates/" + gt(id) + "/runs", null, principal.organizationId(),
            principal.credential(), response);
    }

    private static UUID ds(String id) {
        return KnowledgeController.uuid(id, "Dataset id");
    }

    private static UUID exp(String id) {
        return KnowledgeController.uuid(id, "Experiment id");
    }

    private static UUID promo(String id) {
        return KnowledgeController.uuid(id, "Promotion id");
    }

    private static UUID gt(String id) {
        return KnowledgeController.uuid(id, "Gate id");
    }
}
