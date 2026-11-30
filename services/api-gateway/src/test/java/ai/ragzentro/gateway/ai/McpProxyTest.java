package ai.ragzentro.gateway.ai;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import com.sun.net.httpserver.HttpServer;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

/** MCP and connector routes (v0.12) against a REAL local HTTP server standing in for the ai-engine. */
@SpringBootTest(properties = {
    "spring.flyway.enabled=false",
    "spring.datasource.url=jdbc:postgresql://127.0.0.1:1/unreachable",
    "ragz.security.api-key=" + McpProxyTest.KEY,
    "ragz.ai-engine.internal-token=internal-secret-token",
})
class McpProxyTest {

    static final String KEY = "test-api-key-0123456789-abcdefghijkl";
    static final String KB = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
    static final String ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
    static final Map<String, String> LAST = new ConcurrentHashMap<>();
    static final HttpServer ENGINE = startEngine();

    static HttpServer startEngine() {
        try {
            HttpServer s = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            s.createContext("/", ex -> {
                LAST.clear();
                LAST.put("method", ex.getRequestMethod());
                LAST.put("uri", ex.getRequestURI().getRawPath()
                    + (ex.getRequestURI().getRawQuery() == null ? "" : "?" + ex.getRequestURI().getRawQuery()));
                LAST.put("body", new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                ex.getRequestHeaders().forEach((k, v) -> LAST.put("h:" + k.toLowerCase(), String.join(",", v)));
                boolean chat = false;
                String body = chat
                    ? "event: run\ndata: {\"id\":\"r\"}\n\nevent: step\ndata: {\"step\":1}\n\n"
                        + "event: done\ndata: {\"status\":\"succeeded\"}\n\n"
                    : "{\"ok\":true}";
                byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
                ex.getResponseHeaders().set("Content-Type", chat ? "text/event-stream" : "application/json");
                ex.sendResponseHeaders(200, bytes.length);
                ex.getResponseBody().write(bytes);
                ex.close();
            });
            s.start();
            return s;
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }

    @DynamicPropertySource
    static void engine(DynamicPropertyRegistry registry) {
        registry.add("ragz.ai-engine.base-url", () -> "http://127.0.0.1:" + ENGINE.getAddress().getPort());
    }

    @AfterAll
    static void stop() {
        ENGINE.stop(0);
    }

    @Autowired
    private WebApplicationContext context;

    private MockMvc mvc;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(SecurityMockMvcConfigurers.springSecurity()).build();
        LAST.clear();
    }

    private static String auth() {
        return "Bearer " + KEY;
    }

    @Test
    void routesRequireAuthentication() throws Exception {
        mvc.perform(get("/api/v1/mcp-servers")).andExpect(status().isUnauthorized());
        mvc.perform(post("/api/v1/mcp").contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/knowledge-bases/" + KB + "/connectors")).andExpect(status().isUnauthorized());
        assertThat(LAST).isEmpty();
    }

    @Test
    void mcpEndpointForwardsProtocolHeadersButNeverCredentials() throws Exception {
        String body = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"search_knowledge_base\"}}";
        mvc.perform(post("/api/v1/mcp").header("Authorization", auth())
                .header("MCP-Protocol-Version", "2026-07-28").header("Mcp-Method", "tools/call")
                .header("Mcp-Name", "search_knowledge_base").header("Mcp-Param-Region", "eu")
                .header("X-Organization-ID", "11111111-1111-1111-1111-111111111111")
                .header("X-Internal-Token", "spoofed").header("Cookie", "a=b")
                .contentType(MediaType.APPLICATION_JSON).content(body))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/mcp");
        assertThat(LAST.get("body")).isEqualTo(body);
        assertThat(LAST.get("h:mcp-protocol-version")).isEqualTo("2026-07-28");
        assertThat(LAST.get("h:mcp-method")).isEqualTo("tools/call");
        assertThat(LAST.get("h:mcp-name")).isEqualTo("search_knowledge_base");
        assertThat(LAST.get("h:mcp-param-region")).isEqualTo("eu");
        assertThat(LAST.get("h:x-organization-id")).isEqualTo("00000000-0000-0000-0000-000000000001");
        assertThat(LAST.get("h:x-internal-token")).isEqualTo("internal-secret-token");
        assertThat(LAST).doesNotContainKeys("h:authorization", "h:cookie");
    }

    @Test
    void mcpEndpointRejectsForeignOriginsAndStreams() throws Exception {
        mvc.perform(post("/api/v1/mcp").header("Authorization", auth()).header("Origin", "https://evil.example")
                .contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isForbidden());
        mvc.perform(get("/api/v1/mcp").header("Authorization", auth())).andExpect(status().isMethodNotAllowed());
        mvc.perform(delete("/api/v1/mcp").header("Authorization", auth())).andExpect(status().isMethodNotAllowed());
        assertThat(LAST).isEmpty();
    }

    @Test
    void managementAndConnectorRoutesAreForwarded() throws Exception {
        mvc.perform(get("/api/v1/mcp-servers").header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/mcp-servers");
        mvc.perform(post("/api/v1/mcp-servers").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"crm\",\"token\":\"t\"}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("body")).isEqualTo("{\"name\":\"crm\",\"token\":\"t\"}");
        mvc.perform(post("/api/v1/mcp-servers/" + ID + "/refresh").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/mcp-servers/" + ID + "/refresh");
        mvc.perform(patch("/api/v1/mcp-tools/" + ID).header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"read_only\":true}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("PATCH");
        mvc.perform(delete("/api/v1/mcp-servers/" + ID).header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("DELETE");

        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/connectors").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"kind\":\"web\"}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases/" + KB + "/connectors");
        mvc.perform(post("/api/v1/connectors/" + ID + "/sync").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/connectors/" + ID + "/sync");
        mvc.perform(delete("/api/v1/connectors/" + ID).param("delete_documents", "true").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/connectors/" + ID + "?delete_documents=true");
        mvc.perform(get("/api/v1/connectors/" + ID + "/items").param("limit", "5").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/connectors/" + ID + "/items?limit=5");
        mvc.perform(get("/api/v1/connector-options").header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/connector-options");
    }

    @Test
    void rejectsInvalidInputBeforeForwarding() throws Exception {
        mvc.perform(post("/api/v1/mcp-servers/nope/refresh").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/connectors/" + ID + "/items?limit=0").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/mcp").header("Authorization", auth()).contentType(MediaType.TEXT_PLAIN).content("x"))
            .andExpect(status().isUnsupportedMediaType());
        assertThat(LAST).isEmpty();
    }
}
