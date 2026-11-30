package ai.ragzentro.gateway.ai;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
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

/** v0.15 routes (prompts, conversation rename/export, provider edit) against a REAL local HTTP server standing in for the ai-engine. */
@SpringBootTest(properties = {
    "spring.flyway.enabled=false",
    "spring.datasource.url=jdbc:postgresql://127.0.0.1:1/unreachable",
    "ragz.security.api-key=" + WorkspaceProxyTest.KEY,
    "ragz.ai-engine.internal-token=internal-secret-token",
})
class WorkspaceProxyTest {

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
    void promptRoutesForwardWithTheActorAndValidateInput() throws Exception {
        mvc.perform(post("/api/v1/prompts").contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isUnauthorized());
        mvc.perform(post("/api/v1/prompts").header("Authorization", auth()).header("X-Actor", "admin")
                .contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"p\",\"template\":\"Hi {{x}}\"}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/prompts");
        assertThat(LAST.get("h:x-actor")).isEqualTo("api-key");
        assertThat(LAST.get("h:x-organization-id")).isEqualTo("00000000-0000-0000-0000-000000000001");
        mvc.perform(get("/api/v1/prompts?q=refund policy&limit=5").header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/prompts?limit=5&q=refund+policy");
        mvc.perform(post("/api/v1/prompts/" + RUN + "/versions").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"template\":\"x\"}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/prompts/" + RUN + "/versions");
        assertThat(LAST.get("h:x-actor")).isEqualTo("api-key");
        mvc.perform(post("/api/v1/prompts/" + RUN + "/render").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isOk());
        mvc.perform(patch("/api/v1/prompts/" + RUN).header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"q\"}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("PATCH");
        mvc.perform(delete("/api/v1/prompts/" + RUN).header("Authorization", auth())).andExpect(status().isOk());
        LAST.clear();
        mvc.perform(get("/api/v1/prompts/nope").header("Authorization", auth())).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/prompts?limit=0").header("Authorization", auth())).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/prompts?q=" + "x".repeat(101)).header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        assertThat(LAST).isEmpty();
    }

    @Test
    void conversationsCanBeRenamedAndExported() throws Exception {
        mvc.perform(patch("/api/v1/conversations/" + RUN).header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"title\":\"Refunds\"}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/conversations/" + RUN);
        assertThat(LAST.get("body")).isEqualTo("{\"title\":\"Refunds\"}");
        mvc.perform(get("/api/v1/conversations/" + RUN + "/export?format=json").header("Authorization", auth()))
            .andExpect(status().isOk())
            .andExpect(header().string("Content-Disposition", "attachment; filename=\"conversation-" + RUN + ".json\""));
        assertThat(LAST.get("uri")).isEqualTo("/v1/conversations/" + RUN + "/export?format=json");
        LAST.clear();
        mvc.perform(get("/api/v1/conversations/" + RUN + "/export?format=pdf").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        assertThat(LAST).isEmpty();
    }

    @Test
    void providersAreEditedInPlace() throws Exception {
        mvc.perform(patch("/api/v1/providers/" + RUN).header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"enabled\":false}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("PATCH");
        assertThat(LAST.get("uri")).isEqualTo("/v1/providers/" + RUN);
        LAST.clear();
        mvc.perform(patch("/api/v1/providers/x").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isBadRequest());
        assertThat(LAST).isEmpty();
    }
}
