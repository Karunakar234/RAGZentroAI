package ai.ragzentro.gateway.ai;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import ai.ragzentro.gateway.config.RagzProperties;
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
import org.springframework.web.bind.annotation.RestController;

/**
 * MCP (v0.12): the organization's MCP servers and tools (management), and RAGZentro's own MCP endpoint
 * ({@code POST /api/v1/mcp}, Streamable HTTP) for other applications, authenticated like every API call.
 */
@RestController
@RequestMapping("/api/v1")
@Tag(name = "MCP")
public class McpController {

    /** MCP request headers passed to the engine; values were already validated by the servlet container. */
    private static final Pattern MCP_HEADER = Pattern.compile("(?i)^(mcp-protocol-version|mcp-method|mcp-name|mcp-param-[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64})$");
    private static final int MAX_HEADER_VALUE = 1000;

    private final AiEngineProxy proxy;
    private final RagzProperties props;

    public McpController(AiEngineProxy proxy, RagzProperties props) {
        this.proxy = proxy;
        this.props = props;
    }

    // ------------------------------------------------------------------ management
    @GetMapping("/mcp-servers")
    @Operation(summary = "MCP servers with their tools, and the local servers this platform allows")
    public void list(@AuthenticationPrincipal TenantPrincipal principal, HttpServletResponse response) throws IOException {
        proxy.forward("GET", "/v1/mcp-servers", null, principal.organizationId(), response);
    }

    @PostMapping("/mcp-servers")
    @Operation(summary = "Connect an MCP server: {name, transport: http, url, token?} or {name, transport: stdio, "
        + "command_key}. Tokens are stored encrypted and never returned")
    public void create(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                       HttpServletResponse response) throws IOException {
        proxy.forward("POST", "/v1/mcp-servers", AiController.readJsonBody(request), principal.organizationId(), response);
    }

    @PostMapping("/mcp-servers/{id}/refresh")
    @Operation(summary = "Reconnect and re-list the server's tools (a changed input schema needs approval again)")
    public void refresh(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                        HttpServletResponse response) throws IOException {
        UUID server = KnowledgeController.uuid(id, "MCP server id");
        proxy.forward("POST", "/v1/mcp-servers/" + server + "/refresh", null, principal.organizationId(), response);
    }

    @PatchMapping("/mcp-servers/{id}")
    @Operation(summary = "Enable or disable a server ({\"enabled\": bool})")
    public void update(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletRequest request, HttpServletResponse response) throws IOException {
        UUID server = KnowledgeController.uuid(id, "MCP server id");
        proxy.forward("PATCH", "/v1/mcp-servers/" + server, AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    @DeleteMapping("/mcp-servers/{id}")
    @Operation(summary = "Remove a server with its tools")
    public void delete(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                       HttpServletResponse response) throws IOException {
        UUID server = KnowledgeController.uuid(id, "MCP server id");
        proxy.forward("DELETE", "/v1/mcp-servers/" + server, null, principal.organizationId(), response);
    }

    @PatchMapping("/mcp-tools/{id}")
    @Operation(summary = "Enable/disable a tool, or mark it read-only so agents may run it without approval "
        + "({\"enabled\": bool, \"read_only\": bool})")
    public void updateTool(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id,
                           HttpServletRequest request, HttpServletResponse response) throws IOException {
        UUID tool = KnowledgeController.uuid(id, "MCP tool id");
        proxy.forward("PATCH", "/v1/mcp-tools/" + tool, AiController.readJsonBody(request),
            principal.organizationId(), response);
    }

    // ------------------------------------------------------------------ RAGZentro as an MCP server
    @PostMapping("/mcp")
    @Operation(summary = "MCP endpoint (Streamable HTTP, protocol 2026-07-28 and the 2025 handshake): tools "
        + "list_knowledge_bases, search_knowledge_base, ask_knowledge_base")
    public void mcp(@AuthenticationPrincipal TenantPrincipal principal, HttpServletRequest request,
                    HttpServletResponse response) throws IOException {
        String origin = request.getHeader("Origin");
        if (origin != null && !props.web().allowedOrigins().contains(origin)) {
            // DNS-rebinding protection required by the MCP transport spec
            response.setStatus(HttpStatus.FORBIDDEN.value());
            response.setContentType("application/json");
            response.getOutputStream().write(
                "{\"jsonrpc\":\"2.0\",\"id\":null,\"error\":{\"code\":-32600,\"message\":\"Origin not allowed\"}}"
                    .getBytes(StandardCharsets.UTF_8));
            return;
        }
        Map<String, String> headers = new LinkedHashMap<>();
        var names = request.getHeaderNames();
        while (names.hasMoreElements()) {
            String name = names.nextElement();
            String value = request.getHeader(name);
            if (MCP_HEADER.matcher(name).matches() && value != null && value.length() <= MAX_HEADER_VALUE) {
                headers.put(name, value);
            }
        }
        proxy.forwardWithHeaders("/v1/mcp", AiController.readJsonBody(request), principal.organizationId(),
            headers, response);
    }

    @GetMapping("/mcp")
    @Operation(summary = "Not supported: no standalone streams (405)")
    public void mcpGet(HttpServletResponse response) {
        response.setStatus(HttpStatus.METHOD_NOT_ALLOWED.value());
        response.setHeader("Allow", "POST");
    }

    @DeleteMapping("/mcp")
    @Operation(summary = "Not supported: no sessions to end (405)")
    public void mcpDelete(HttpServletResponse response) {
        mcpGet(response);
    }
}
