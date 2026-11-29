package ai.ragzentro.gateway.ai;

import java.io.IOException;
import java.io.InputStream;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import ai.ragzentro.gateway.security.TenantPrincipal;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;

import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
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
 * Structured data (v0.11): CSV/XLSX uploads and read-only PostgreSQL snapshots as queryable tables, their
 * allow-lists, previews and sandboxed queries. Connection strings go to the ai-engine, which encrypts them;
 * no response ever contains one.
 */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "Structured data")
public class DataController {

    static final long MAX_DATA_BYTES = 20L * 1_048_576;
    private static final int MAX_NAME_LENGTH = 200;

    private final AiEngineProxy proxy;

    public DataController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    private static String kbPath(String id) {
        return "/v1/knowledge-bases/" + KnowledgeController.uuid(id, "Knowledge base id");
    }

    private static String enc(String value) {
        return URLEncoder.encode(value, StandardCharsets.UTF_8);
    }

    private static void checkName(String value, String what, int max) {
        if (value.isBlank() || value.length() > max) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, what + " must be 1-" + max + " characters");
        }
    }

    @GetMapping("/knowledge-bases/{id}/data-sources")
    @Operation(summary = "Data sources of a knowledge base with their tables and column allow-lists")
    public void list(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                     HttpServletResponse response) throws IOException {
        proxy.forward("GET", kbPath(id) + "/data-sources", null, principal.organizationId(), response);
    }

    @PostMapping("/knowledge-bases/{id}/data-sources/upload")
    @Operation(summary = "Upload a CSV, TSV or XLSX file (raw bytes, ?filename=..., optional &name=...); "
        + "every sheet becomes a table")
    public void upload(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       @RequestParam("filename") String filename,
                       @RequestParam(name = "name", required = false) String name,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        String path = kbPath(id) + "/data-sources/upload?filename=";
        checkName(filename, "filename", 1000);
        path += enc(filename);
        if (name != null) {
            checkName(name, "name", MAX_NAME_LENGTH);
            path += "&name=" + enc(name);
        }
        String type = request.getContentType();
        if (type == null || !MediaType.parseMediaType(type).isCompatibleWith(MediaType.APPLICATION_OCTET_STREAM)) {
            throw new AiController.BadRequest(HttpStatus.UNSUPPORTED_MEDIA_TYPE,
                "Send the raw file bytes with Content-Type: application/octet-stream");
        }
        long length = request.getContentLengthLong();
        if (length < 0) {
            throw new AiController.BadRequest(HttpStatus.LENGTH_REQUIRED, "Content-Length is required for uploads");
        }
        if (length > MAX_DATA_BYTES) {
            throw new AiController.BadRequest(HttpStatus.CONTENT_TOO_LARGE, "Data files may be at most 20 MB");
        }
        try (InputStream in = request.getInputStream()) {
            proxy.forwardStream(path, in, length, principal.organizationId(), response);
        }
    }

    @PostMapping("/knowledge-bases/{id}/data-sources/postgres/discover")
    @Operation(summary = "List the tables and columns a read-only PostgreSQL role can read ({\"connection\": ...})")
    public void discover(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                         HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("POST", kbPath(id) + "/data-sources/postgres/discover", AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @PostMapping("/knowledge-bases/{id}/data-sources/postgres")
    @Operation(summary = "Import a read-only snapshot of chosen PostgreSQL tables and columns "
        + "({\"name\", \"connection\", \"tables\": [{\"schema\", \"table\", \"columns\"}]})")
    public void connect(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                        HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("POST", kbPath(id) + "/data-sources/postgres", AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @PostMapping("/data-sources/{sourceId}/sync")
    @Operation(summary = "Re-import a PostgreSQL source's tables (allow-lists are kept)")
    public void sync(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("sourceId") String sourceId,
                     HttpServletResponse response) throws IOException {
        UUID source = KnowledgeController.uuid(sourceId, "Data source id");
        proxy.forward("POST", "/v1/data-sources/" + source + "/sync", null, principal.organizationId(), response);
    }

    @DeleteMapping("/data-sources/{sourceId}")
    @Operation(summary = "Delete a data source with its tables and rows (the stored connection is deleted too)")
    public void delete(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("sourceId") String sourceId,
                       HttpServletResponse response) throws IOException {
        UUID source = KnowledgeController.uuid(sourceId, "Data source id");
        proxy.forward("DELETE", "/v1/data-sources/" + source, null, principal.organizationId(), response);
    }

    @PatchMapping("/data-tables/{tableId}")
    @Operation(summary = "Allow-list: enable or disable a table, allow or hide columns "
        + "({\"enabled\": bool, \"columns\": {\"name\": bool}})")
    public void updateTable(@AuthenticationPrincipal TenantPrincipal principal,
                            @PathVariable("tableId") String tableId, HttpServletRequest request,
                            HttpServletResponse response) throws IOException {
        UUID table = KnowledgeController.uuid(tableId, "Table id");
        proxy.forward("PATCH", "/v1/data-tables/" + table, AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @GetMapping("/data-tables/{tableId}/rows")
    @Operation(summary = "Preview a table's first rows (all columns, for reviewing the allow-list)")
    public void rows(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("tableId") String tableId,
                     @RequestParam(name = "limit", defaultValue = "50") int limit,
                     HttpServletResponse response) throws IOException {
        UUID table = KnowledgeController.uuid(tableId, "Table id");
        if (limit < 1 || limit > 200) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "limit must be 1-200");
        }
        proxy.forward("GET", "/v1/data-tables/" + table + "/rows?limit=" + limit, null,
            principal.organizationId(), response);
    }

    @PostMapping("/knowledge-bases/{id}/data-query")
    @Operation(summary = "Run one read-only SELECT ({\"sql\"}) or a question ({\"question\", \"model\"}) over the "
        + "allow-listed tables, in the sandbox")
    public void query(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                      HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("POST", kbPath(id) + "/data-query", AiController.readJsonBody(request),
            principal.organizationId(), response);
    }
}
