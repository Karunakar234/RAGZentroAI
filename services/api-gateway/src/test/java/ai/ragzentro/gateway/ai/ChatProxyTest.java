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

/** Chat and conversation routes against a REAL local HTTP server standing in for the ai-engine. */
@SpringBootTest(properties = {
    "spring.flyway.enabled=false",
    "spring.datasource.url=jdbc:postgresql://127.0.0.1:1/unreachable",
    "ragz.security.api-key=" + ChatProxyTest.KEY,
    "ragz.ai-engine.internal-token=internal-secret-token",
})
class ChatProxyTest {

    static final String KEY = "test-api-key-0123456789-abcdefghijkl";
    static final String KB = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
    static final String CONV = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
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
                boolean chat = ex.getRequestURI().getPath().endsWith("/chat");
                String body = chat
                    ? "event: retrieval\ndata: {\"sources\":[]}\n\nevent: delta\ndata: {\"content\":\"Hi [S1]\"}\n\n"
                        + "event: done\ndata: {\"status\":\"complete\"}\n\n"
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
    void chatRequiresAuthentication() throws Exception {
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/chat").contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isUnauthorized());
        assertThat(LAST).isEmpty();
    }

    @Test
    void streamsChatEventsWithTheServerControlledOrganization() throws Exception {
        String body = "{\"message\":\"What is the refund window?\",\"model\":\"ollama/qwen3:8b\"}";
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/chat").header("Authorization", auth())
                .header("X-Organization-ID", "11111111-1111-1111-1111-111111111111")
                .contentType(MediaType.APPLICATION_JSON).content(body))
            .andExpect(status().isOk())
            .andExpect(header().string("Content-Type", containsString("text/event-stream")))
            .andExpect(header().string("X-Accel-Buffering", "no"))
            .andExpect(content().string(containsString("event: delta\ndata: {\"content\":\"Hi [S1]\"}")));
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases/" + KB + "/chat");
        assertThat(LAST.get("body")).isEqualTo(body);
        assertThat(LAST.get("h:x-organization-id")).isEqualTo("00000000-0000-0000-0000-000000000001");
    }

    @Test
    void conversationRoutesAreForwarded() throws Exception {
        mvc.perform(get("/api/v1/conversations").header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/conversations?limit=50");
        mvc.perform(get("/api/v1/conversations?knowledge_base_id=" + KB + "&limit=10").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/conversations?limit=10&knowledge_base_id=" + KB);
        mvc.perform(get("/api/v1/conversations/" + CONV).header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/conversations/" + CONV);
        mvc.perform(delete("/api/v1/conversations/" + CONV).header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("DELETE");
    }

    @Test
    void rejectsInvalidInputBeforeForwarding() throws Exception {
        mvc.perform(post("/api/v1/knowledge-bases/not-a-uuid/chat").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/chat").header("Authorization", auth())
                .contentType(MediaType.TEXT_PLAIN).content("hi"))
            .andExpect(status().isUnsupportedMediaType());
        mvc.perform(get("/api/v1/conversations?knowledge_base_id=x").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/conversations?limit=0").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/conversations/nope").header("Authorization", auth())).andExpect(status().isBadRequest());
        assertThat(LAST).isEmpty();
    }
}
