package ai.ragzentro.gateway.ai;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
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

/** Agent-run routes against a REAL local HTTP server standing in for the ai-engine. */
@SpringBootTest(properties = {
    "spring.flyway.enabled=false",
    "spring.datasource.url=jdbc:postgresql://127.0.0.1:1/unreachable",
    "ragz.security.api-key=" + AgentProxyTest.KEY,
    "ragz.ai-engine.internal-token=internal-secret-token",
})
class AgentProxyTest {

    static final String KEY = "test-api-key-0123456789-abcdefghijkl";
    static final String KB = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
    static final String RUN = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
    static final String APPROVAL = "9e0f1a2b-3c4d-4e5f-8a6b-7c8d9e0f1a2b";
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
                boolean chat = ex.getRequestURI().getPath().endsWith("/agent-runs") && "POST".equals(ex.getRequestMethod());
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
    void agentRoutesRequireAuthentication() throws Exception {
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/agent-runs").contentType(MediaType.APPLICATION_JSON)
                .content("{}"))
            .andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/agent-runs")).andExpect(status().isUnauthorized());
        mvc.perform(post("/api/v1/agent-runs/" + RUN + "/approvals/" + APPROVAL)
                .contentType(MediaType.APPLICATION_JSON).content("{\"approve\":true}"))
            .andExpect(status().isUnauthorized());
        assertThat(LAST).isEmpty();
    }

    @Test
    void streamsRunEventsWithTheServerControlledOrganization() throws Exception {
        String body = "{\"question\":\"Refund window?\",\"model\":\"ollama/qwen3:8b\"}";
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/agent-runs").header("Authorization", auth())
                .header("X-Organization-ID", "11111111-1111-1111-1111-111111111111")
                .header("X-Actor", "admin")
                .contentType(MediaType.APPLICATION_JSON).content(body))
            .andExpect(status().isOk())
            .andExpect(header().string("Content-Type", containsString("text/event-stream")))
            .andExpect(content().string(containsString("event: step\ndata: {\"step\":1}")));
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases/" + KB + "/agent-runs");
        assertThat(LAST.get("body")).isEqualTo(body);
        assertThat(LAST.get("h:x-organization-id")).isEqualTo("00000000-0000-0000-0000-000000000001");
        assertThat(LAST.get("h:x-actor")).isEqualTo("api-key");  // the principal, never the client's "admin"
        assertThat(LAST).doesNotContainKey("h:authorization");
    }

    @Test
    void approvalsCarryTheAuthenticatedActorNotAClientValue() throws Exception {
        mvc.perform(post("/api/v1/agent-runs/" + RUN + "/approvals/" + APPROVAL).header("Authorization", auth())
                .header("X-Actor", "someone-else")
                .contentType(MediaType.APPLICATION_JSON).content("{\"approve\":true}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/agent-runs/" + RUN + "/approvals/" + APPROVAL);
        assertThat(LAST.get("h:x-actor")).isEqualTo("api-key");
        assertThat(LAST.get("body")).isEqualTo("{\"approve\":true}");
    }

    @Test
    void runHistoryRoutesAreForwarded() throws Exception {
        mvc.perform(get("/api/v1/agent-runs").header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/agent-runs?limit=50");
        mvc.perform(get("/api/v1/agent-runs?knowledge_base_id=" + KB + "&limit=5").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/agent-runs?limit=5&knowledge_base_id=" + KB);
        mvc.perform(get("/api/v1/agent-runs/" + RUN).header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/agent-runs/" + RUN);
        mvc.perform(delete("/api/v1/agent-runs/" + RUN).header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("DELETE");
    }

    @Test
    void rejectsInvalidInputBeforeForwarding() throws Exception {
        mvc.perform(post("/api/v1/knowledge-bases/not-a-uuid/agent-runs").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/agent-runs").header("Authorization", auth())
                .contentType(MediaType.TEXT_PLAIN).content("hi"))
            .andExpect(status().isUnsupportedMediaType());
        mvc.perform(post("/api/v1/agent-runs/" + RUN + "/approvals/nope").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/agent-runs?limit=500").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/agent-runs/x").header("Authorization", auth())).andExpect(status().isBadRequest());
        assertThat(LAST).isEmpty();
    }
}
