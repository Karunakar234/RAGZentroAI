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
 * Knowledge bases and documents (v0.3). Same rules as {@link AiController}: an explicit allow-list,
 * every value that becomes part of the upstream URL is validated, and bodies are size-limited.
 *
 * <p>Uploads are the raw file bytes ({@code application/octet-stream}) with the file name in the
 * {@code filename} query parameter. They are streamed to the ai-engine without being buffered, and
 * must declare a Content-Length so the size limit is enforced before any byte is forwarded.
 */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "Knowledge")
public class KnowledgeController {

    static final long MAX_UPLOAD_BYTES = 50L * 1024 * 1024;  // 50 MiB, matches the ai-engine default
    static final int MAX_FILENAME_LENGTH = 255;

    private final AiEngineProxy proxy;

    public KnowledgeController(AiEngineProxy proxy) {
        this.proxy = proxy;
    }

    static UUID uuid(String value, String what) {
        try {
            UUID id = UUID.fromString(value);
            if (!id.toString().equalsIgnoreCase(value)) {  // UUID.fromString accepts some non-canonical forms
                throw new IllegalArgumentException();
            }
            return id;
        } catch (IllegalArgumentException e) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, what + " must be a UUID");
        }
    }

    private static String enc(String value) {
        return URLEncoder.encode(value, StandardCharsets.UTF_8);
    }

    // ------------------------------------------------------------------ knowledge bases
    @GetMapping("/knowledge-bases")
    @Operation(summary = "List knowledge bases with document and chunk counts")
    public void list(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/knowledge-bases", null, principal.organizationId(), response);
    }

    @PostMapping("/knowledge-bases")
    @Operation(summary = "Create a knowledge base; the embedding model is probed to fix the vector size")
    public void create(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                       HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/knowledge-bases", AiController.readJsonBody(request), principal.organizationId(),
            response);
    }

    @GetMapping("/knowledge-bases/{id}")
    @Operation(summary = "Get a knowledge base")
    public void get(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                    HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/knowledge-bases/" + uuid(id, "Knowledge base id"), null,
            principal.organizationId(), response);
    }

    @PatchMapping("/knowledge-bases/{id}")
    @Operation(summary = "Update a knowledge base: name, description, retrieval settings (strategy, weights, "
        + "rerank model, language) or embedding model. Changing the embedding model or language re-indexes "
        + "every document")
    public void update(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        proxy.forward("PATCH", "/v1/knowledge-bases/" + uuid(id, "Knowledge base id"), AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @DeleteMapping("/knowledge-bases/{id}")
    @Operation(summary = "Delete a knowledge base with all its documents, chunks and stored files")
    public void delete(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletResponse response) throws IOException {
        proxy.forward("DELETE", "/v1/knowledge-bases/" + uuid(id, "Knowledge base id"), null,
            principal.organizationId(), response);
    }

    @PostMapping("/knowledge-bases/{id}/search")
    @Operation(summary = "Semantic search preview over a knowledge base (full RAG arrives in v0.4)")
    public void search(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        UUID kb = uuid(id, "Knowledge base id");
        proxy.forward("POST", "/v1/knowledge-bases/" + kb + "/search", AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    // ------------------------------------------------------------------ documents
    @GetMapping("/knowledge-bases/{id}/documents")
    @Operation(summary = "List documents with their latest ingestion job")
    public void documents(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                          HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/knowledge-bases/" + uuid(id, "Knowledge base id") + "/documents", null,
            principal.organizationId(), response);
    }

    @PostMapping("/knowledge-bases/{id}/documents")
    @Operation(summary = "Upload a document (raw bytes, application/octet-stream, ?filename=...). "
        + "Returns 202 with the queued job, or 200 when identical content already exists")
    public void upload(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       @RequestParam("filename") String filename, HttpServletRequest request,
                       HttpServletResponse response) throws IOException {
        UUID kb = uuid(id, "Knowledge base id");
        if (filename.isBlank() || filename.length() > MAX_FILENAME_LENGTH) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST,
                "filename must be 1-" + MAX_FILENAME_LENGTH + " characters");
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
        if (length > MAX_UPLOAD_BYTES) {
            throw new AiController.BadRequest(HttpStatus.CONTENT_TOO_LARGE,
                "Files may be at most " + (MAX_UPLOAD_BYTES / 1_048_576) + " MB");
        }
        try (InputStream in = request.getInputStream()) {
            proxy.forwardStream("/v1/knowledge-bases/" + kb + "/documents?filename=" + enc(filename), in, length,
                principal.organizationId(), response);
        }
    }

    @GetMapping("/documents/{id}")
    @Operation(summary = "Document details: status, versions and recent ingestion jobs")
    public void document(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                         HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/documents/" + uuid(id, "Document id"), null, principal.organizationId(), response);
    }

    @GetMapping("/documents/{id}/chunks")
    @Operation(summary = "The indexed chunks of a document, in order")
    public void chunks(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       @RequestParam(name = "limit", defaultValue = "50") int limit,
                       @RequestParam(name = "offset", defaultValue = "0") int offset,
                       HttpServletResponse response) throws IOException {
        if (limit < 1 || limit > 200 || offset < 0 || offset > 1_000_000) {
            throw new AiController.BadRequest(HttpStatus.BAD_REQUEST, "limit must be 1-200 and offset 0-1000000");
        }
        proxy.forward("GET", "/v1/documents/" + uuid(id, "Document id") + "/chunks?limit=" + limit + "&offset=" + offset,
            null, principal.organizationId(), response);
    }

    @PostMapping("/documents/{id}/reindex")
    @Operation(summary = "Queue the document for re-indexing")
    public void reindex(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                        HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/documents/" + uuid(id, "Document id") + "/reindex", null,
            principal.organizationId(), response);
    }

    @GetMapping("/documents/{id}/assets")
    @Operation(summary = "Images of a document: scanned pages and embedded or uploaded images (v0.10)")
    public void assets(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/documents/" + uuid(id, "Document id") + "/assets", null,
            principal.organizationId(), response);
    }

    @GetMapping("/documents/{id}/assets/{assetId}")
    @Operation(summary = "One image as PNG (always re-encoded by the server; served with nosniff and a sandbox CSP)")
    public void asset(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                      @PathVariable("assetId") String assetId, HttpServletResponse response) throws IOException {
        UUID doc = uuid(id, "Document id");
        UUID asset = uuid(assetId, "Asset id");
        response.setHeader("Content-Security-Policy", "default-src 'none'; sandbox");
        proxy.forward("GET", "/v1/documents/" + doc + "/assets/" + asset, null, principal.organizationId(), response);
    }

    @DeleteMapping("/documents/{id}")
    @Operation(summary = "Delete a document, its chunks, versions and stored files")
    public void deleteDocument(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                               HttpServletResponse response) throws IOException {
        proxy.forward("DELETE", "/v1/documents/" + uuid(id, "Document id"), null, principal.organizationId(), response);
    }
}
