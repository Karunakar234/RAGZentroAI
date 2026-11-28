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

import ai.ragzentro.gateway.web.CorrelationIdFilter;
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

/**
 * The gateway's model API against a REAL local HTTP server standing in for the ai-engine.
 * Verifies authentication, the route allow-list, header hygiene, body limits and SSE pass-through.
 */
@SpringBootTest(properties = {
    "spring.flyway.enabled=false",
    "spring.datasource.url=jdbc:postgresql://127.0.0.1:1/unreachable",
    "ragz.security.api-key=" + AiProxyTest.KEY,
    "ragz.ai-engine.internal-token=internal-secret-token",
})
class AiProxyTest {

    static final String KEY = "test-api-key-0123456789-abcdefghijkl";
    static final Map<String, String> LAST = new ConcurrentHashMap<>();
    static final HttpServer ENGINE = startEngine();

    static HttpServer startEngine() {
        try {
            HttpServer s = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            s.createContext("/", ex -> {
                LAST.clear();
                LAST.put("method", ex.getRequestMethod());
                LAST.put("uri", ex.getRequestURI().toString());
                LAST.put("body", new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                ex.getRequestHeaders().forEach((k, v) -> LAST.put("h:" + k.toLowerCase(), String.join(",", v)));
                String path = ex.getRequestURI().getPath();
                String body;
                String type = "application/json";
                int code = 200;
                if (path.equals("/v1/chat/completions") && LAST.get("body").contains("\"stream\":true")) {
                    type = "text/event-stream";
                    body = "event: start\ndata: {\"model\":\"ollama/x\"}\n\nevent: delta\ndata: {\"content\":\"Hi\"}\n\n"
                        + "event: done\ndata: {}\n\n";
                } else if (path.startsWith("/v1/providers/") && ex.getRequestMethod().equals("DELETE")) {
                    code = 204;
                    body = "";
                } else {
                    body = "{\"ok\":true,\"path\":\"" + path + "\"}";
                }
                byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
                ex.getResponseHeaders().set("Content-Type", type);
                ex.sendResponseHeaders(code, code == 204 ? -1 : bytes.length);
                if (code != 204) {
                    ex.getResponseBody().write(bytes);
                }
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

    @Autowired
    private CorrelationIdFilter correlationIdFilter;

    private MockMvc mvc;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context)
            .addFilters(correlationIdFilter)
            .apply(SecurityMockMvcConfigurers.springSecurity())
            .build();
        LAST.clear();
    }

    private static String bearer(String key) {
        return "Bearer " + key;
    }

    @Test
    void requiresAValidApiKey() throws Exception {
        mvc.perform(get("/api/v1/models")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/models").header("Authorization", bearer("wrong-key-wrong-key-wrong-key-xx")))
            .andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/models").header("Authorization", "Basic " + KEY)).andExpect(status().isUnauthorized());
        assertThat(LAST).as("nothing was forwarded").isEmpty();
    }

    @Test
    void forwardsWithServerControlledHeadersOnly() throws Exception {
        mvc.perform(get("/api/v1/models")
                .header("Authorization", bearer(KEY))
                .header("X-Correlation-ID", "corr-proxy-0001")
                .header("X-Organization-ID", "11111111-1111-1111-1111-111111111111")  // client attempt: ignored
                .header("X-Internal-Token", "forged"))
            .andExpect(status().isOk())
            .andExpect(content().string(containsString("/v1/models")))
            .andExpect(header().string("Cache-Control", "no-store"));
        assertThat(LAST.get("uri")).isEqualTo("/v1/models");
        assertThat(LAST.get("h:x-organization-id")).isEqualTo("00000000-0000-0000-0000-000000000001");
        assertThat(LAST.get("h:x-internal-token")).isEqualTo("internal-secret-token");
        assertThat(LAST.get("h:x-correlation-id")).isEqualTo("corr-proxy-0001");
        assertThat(LAST).doesNotContainKey("h:authorization");
    }

    @Test
    void streamsServerSentEventsThrough() throws Exception {
        mvc.perform(post("/api/v1/chat/completions").header("Authorization", bearer(KEY))
                .contentType(MediaType.APPLICATION_JSON)
                .content("{\"model\":\"ollama/x\",\"stream\":true,\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}]}"))
            .andExpect(status().isOk())
            .andExpect(header().string("Content-Type", containsString("text/event-stream")))
            .andExpect(header().string("X-Accel-Buffering", "no"))
            .andExpect(content().string(containsString("event: delta\ndata: {\"content\":\"Hi\"}")));
        assertThat(LAST.get("method")).isEqualTo("POST");
        assertThat(LAST.get("body")).contains("\"stream\":true");
        assertThat(LAST.get("h:content-type")).isEqualTo("application/json");
    }

    @Test
    void enforcesBodyLimitAndJsonContentType() throws Exception {
        byte[] big = new byte[AiController.MAX_BODY_BYTES + 10];
        java.util.Arrays.fill(big, (byte) 'a');
        mvc.perform(post("/api/v1/chat/completions").header("Authorization", bearer(KEY))
                .contentType(MediaType.APPLICATION_JSON).content(big))
            .andExpect(status().isPayloadTooLarge());
        mvc.perform(post("/api/v1/chat/completions").header("Authorization", bearer(KEY))
                .contentType(MediaType.TEXT_PLAIN).content("hi"))
            .andExpect(status().isUnsupportedMediaType());
        assertThat(LAST).isEmpty();
    }

    @Test
    void validatesValuesThatBecomePartOfTheUpstreamUrl() throws Exception {
        mvc.perform(delete("/api/v1/providers/not-a-uuid").header("Authorization", bearer(KEY)))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/usage/summary?days=9999").header("Authorization", bearer(KEY)))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/usage/summary?days=abc").header("Authorization", bearer(KEY)))
            .andExpect(status().isBadRequest());
        assertThat(LAST).isEmpty();

        mvc.perform(delete("/api/v1/providers/5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f").header("Authorization", bearer(KEY)))
            .andExpect(status().isNoContent());
        assertThat(LAST.get("uri")).isEqualTo("/v1/providers/5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f");
        mvc.perform(get("/api/v1/usage/summary?days=7").header("Authorization", bearer(KEY))).andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/usage/summary?days=7");
    }

    @Test
    void onlyAllowListedRoutesExist() throws Exception {
        mvc.perform(get("/api/v1/system/info").header("Authorization", bearer(KEY))).andExpect(status().isNotFound());
        mvc.perform(get("/api/v1/admin/anything").header("Authorization", bearer(KEY))).andExpect(status().isNotFound());
        assertThat(LAST).isEmpty();
    }
}
