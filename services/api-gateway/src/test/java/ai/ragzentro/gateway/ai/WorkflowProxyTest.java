package ai.ragzentro.gateway.ai;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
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

/** v0.16 workflow routes and the public, signature-checked webhook route against a REAL local HTTP server standing in for the ai-engine. */
@SpringBootTest(properties = {
    "spring.flyway.enabled=false",
    "spring.datasource.url=jdbc:postgresql://127.0.0.1:1/unreachable",
    "ragz.security.api-key=" + WorkflowProxyTest.KEY,
    "ragz.ai-engine.internal-token=internal-secret-token",
})
class WorkflowProxyTest {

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
                boolean chat = ex.getRequestURI().getPath().endsWith("/orchestrations") && "POST".equals(ex.getRequestMethod());
                String body = chat
                    ? "event: plan\ndata: {\"steps\":[]}\n\nevent: step\ndata: {\"step\":1}\n\n"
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
    void workflowRoutesNeedAuthAndCarryTheActor() throws Exception {
        mvc.perform(get("/api/v1/workflows")).andExpect(status().isUnauthorized());
        mvc.perform(post("/api/v1/workflows/" + RUN + "/runs").contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isUnauthorized());
        assertThat(LAST).isEmpty();
        mvc.perform(put("/api/v1/workflows/" + RUN + "/draft").header("Authorization", auth()).header("X-Actor", "admin")
                .contentType(MediaType.APPLICATION_JSON).content("{\"graph\":{}}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("PUT");
        assertThat(LAST.get("uri")).isEqualTo("/v1/workflows/" + RUN + "/draft");
        assertThat(LAST.get("h:x-actor")).isEqualTo("api-key");
        assertThat(LAST.get("h:x-organization-id")).isEqualTo("00000000-0000-0000-0000-000000000001");
        mvc.perform(post("/api/v1/workflows/" + RUN + "/runs").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"input\":{}}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("h:x-actor")).isEqualTo("api-key");
        mvc.perform(post("/api/v1/workflow-runs/" + RUN + "/approvals/" + APPROVAL).header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"approve\":true}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/workflow-runs/" + RUN + "/approvals/" + APPROVAL);
        mvc.perform(get("/api/v1/workflows/" + RUN + "/diff?from=1&to=2").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/workflows/" + RUN + "/diff?from=1&to=2");
        mvc.perform(get("/api/v1/workflow-runs?workflow_id=" + RUN + "&limit=5").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/workflow-runs?limit=5&workflow_id=" + RUN);
        LAST.clear();
        mvc.perform(get("/api/v1/workflows/nope").header("Authorization", auth())).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/workflow-runs?limit=0").header("Authorization", auth())).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/workflows/" + RUN + "/diff?from=0&to=2").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        assertThat(LAST).isEmpty();
    }

    @Test
    void webhooksArePublicButOnlyForwardSignedRequestsForTheOrganizationInTheUrl() throws Exception {
        String org = "11111111-2222-4333-8444-555555555555";
        mvc.perform(post("/api/v1/hooks/" + org + "/" + RUN).contentType(MediaType.APPLICATION_JSON).content("{\"a\":1}")
                .header("X-Ragz-Timestamp", "1700000000").header("X-Ragz-Signature", "sha256=abc")
                .header("X-Organization-ID", "00000000-0000-0000-0000-000000000001"))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/hooks/" + RUN);
        assertThat(LAST.get("h:x-organization-id")).isEqualTo(org);
        assertThat(LAST.get("h:x-ragz-signature")).isEqualTo("sha256=abc");
        assertThat(LAST.get("h:x-ragz-timestamp")).isEqualTo("1700000000");
        assertThat(LAST.get("body")).isEqualTo("{\"a\":1}");
        assertThat(LAST).doesNotContainKey("h:x-actor");
        LAST.clear();
        mvc.perform(post("/api/v1/hooks/" + org + "/" + RUN).contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isUnauthorized());
        mvc.perform(post("/api/v1/hooks/not-a-uuid/" + RUN).contentType(MediaType.APPLICATION_JSON).content("{}")
                .header("X-Ragz-Timestamp", "1").header("X-Ragz-Signature", "sha256=a"))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/hooks/" + org + "/" + RUN)).andExpect(status().isUnauthorized());
        assertThat(LAST).isEmpty();
    }
}
