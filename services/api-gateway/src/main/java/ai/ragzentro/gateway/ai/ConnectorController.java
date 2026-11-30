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

/** Connectors (v0.12): web pages, GitHub repositories and shared folders syncing into a knowledge base. */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "Connectors")
public class ConnectorController {

    private final AiEngineProxy proxy;

    public ConnectorController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    @GetMapping("/connector-options")
    @Operation(summary = "Connector kinds and the folders this platform shares")
    public void options(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response)
            throws IOException {
        proxy.forward("GET", "/v1/connector-options", null, principal.organizationId(), response);
    }

    @GetMapping("/knowledge-bases/{id}/connectors")
    @Operation(summary = "Connectors of a knowledge base with their last sync")
    public void list(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     HttpServletResponse response) throws IOException {
        UUID kb = KnowledgeController.uuid(id, "Knowledge base id");
        proxy.forward("GET", "/v1/knowledge-bases/" + kb + "/connectors", null, principal.organizationId(), response);
    }

    @PostMapping("/knowledge-bases/{id}/connectors")
    @Operation(summary = "Add a connector ({name, kind: web|github|folder, config, credential?}); credentials "
        + "are stored encrypted and never returned")
    public void create(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        UUID kb = KnowledgeController.uuid(id, "Knowledge base id");
        proxy.forward("POST", "/v1/knowledge-bases/" + kb + "/connectors", AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @GetMapping("/connectors/{id}")
    @Operation(summary = "A connector with its recent syncs")
    public void get(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                    HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/connectors/" + KnowledgeController.uuid(id, "Connector id"), null,
            principal.organizationId(), response);
    }

    @GetMapping("/connectors/{id}/items")
    @Operation(summary = "The connector's items: what was synced, skipped or failed, and why")
    public void items(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                      @RequestParam(name = "limit", defaultValue = "200") int limit,
                      HttpServletResponse response) throws IOException {
        UUID connector = KnowledgeController.uuid(id, "Connector id");
        if (limit < 1 || limit > 1000) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "limit must be 1-1000");
        }
        proxy.forward("GET", "/v1/connectors/" + connector + "/items?limit=" + limit, null,
            principal.organizationId(), response);
    }

    @PatchMapping("/connectors/{id}")
    @Operation(summary = "Rename, change settings, or replace/clear the credential")
    public void update(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        UUID connector = KnowledgeController.uuid(id, "Connector id");
        proxy.forward("PATCH", "/v1/connectors/" + connector, AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @DeleteMapping("/connectors/{id}")
    @Operation(summary = "Delete a connector (?delete_documents=true also deletes the documents it synced)")
    public void delete(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       @RequestParam(name = "delete_documents", defaultValue = "false") boolean deleteDocuments,
                       HttpServletResponse response) throws IOException {
        UUID connector = KnowledgeController.uuid(id, "Connector id");
        proxy.forward("DELETE", "/v1/connectors/" + connector + "?delete_documents=" + deleteDocuments, null,
            principal.organizationId(), response);
    }

    @PostMapping("/connectors/{id}/sync")
    @Operation(summary = "Start a sync (202); one sync per connector runs at a time")
    public void sync(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     HttpServletResponse response) throws IOException {
        UUID connector = KnowledgeController.uuid(id, "Connector id");
        proxy.forward("POST", "/v1/connectors/" + connector + "/sync", null, principal.organizationId(), response);
    }
}
