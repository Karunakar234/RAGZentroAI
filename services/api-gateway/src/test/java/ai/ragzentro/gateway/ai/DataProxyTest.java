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

/** Structured-data routes (v0.11) against a REAL local HTTP server standing in for the ai-engine. */
@SpringBootTest(properties = {
    "spring.flyway.enabled=false",
    "spring.datasource.url=jdbc:postgresql://127.0.0.1:1/unreachable",
    "ragz.security.api-key=" + DataProxyTest.KEY,
    "ragz.ai-engine.internal-token=internal-secret-token",
})
class DataProxyTest {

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
    void dataRoutesRequireAuthentication() throws Exception {
        mvc.perform(get("/api/v1/knowledge-bases/" + KB + "/data-sources")).andExpect(status().isUnauthorized());
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/data-query")
                .contentType(MediaType.APPLICATION_JSON).content("{\"sql\":\"SELECT 1\"}"))
            .andExpect(status().isUnauthorized());
        assertThat(LAST).isEmpty();
    }

    @Test
    void dataRoutesAreForwardedWithTheServerControlledOrganization() throws Exception {
        String spoofed = "11111111-1111-1111-1111-111111111111";
        mvc.perform(get("/api/v1/knowledge-bases/" + KB + "/data-sources").header("Authorization", auth())
                .header("X-Organization-ID", spoofed))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases/" + KB + "/data-sources");
        assertThat(LAST.get("h:x-organization-id")).isEqualTo("00000000-0000-0000-0000-000000000001");
        assertThat(LAST.get("h:x-internal-token")).isEqualTo("internal-secret-token");

        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/data-sources/upload").header("Authorization", auth())
                .param("filename", "Sales Q1.csv").param("name", "Sales")
                .contentType(MediaType.APPLICATION_OCTET_STREAM).content("a,b\n1,2\n"))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri"))
            .isEqualTo("/v1/knowledge-bases/" + KB + "/data-sources/upload?filename=Sales+Q1.csv&name=Sales");
        assertThat(LAST.get("body")).isEqualTo("a,b\n1,2\n");

        String connection = "{\"connection\":\"postgresql://ro:pw@db.example/sales\"}";
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/data-sources/postgres/discover")
                .header("Authorization", auth()).contentType(MediaType.APPLICATION_JSON).content(connection))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases/" + KB + "/data-sources/postgres/discover");
        assertThat(LAST.get("body")).isEqualTo(connection);
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/data-sources/postgres").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases/" + KB + "/data-sources/postgres");

        mvc.perform(post("/api/v1/data-sources/" + ID + "/sync").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/data-sources/" + ID + "/sync");
        mvc.perform(delete("/api/v1/data-sources/" + ID).header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("DELETE");
        mvc.perform(patch("/api/v1/data-tables/" + ID).header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"enabled\":false}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("PATCH");
        assertThat(LAST.get("body")).isEqualTo("{\"enabled\":false}");
        mvc.perform(get("/api/v1/data-tables/" + ID + "/rows").param("limit", "20").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/data-tables/" + ID + "/rows?limit=20");
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/data-query").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"sql\":\"SELECT 1\"}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases/" + KB + "/data-query");
    }

    @Test
    void rejectsInvalidInputBeforeForwarding() throws Exception {
        mvc.perform(get("/api/v1/knowledge-bases/nope/data-sources").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        mvc.perform(delete("/api/v1/data-sources/nope").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/data-tables/" + ID + "/rows?limit=500").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/data-sources/upload").header("Authorization", auth())
                .param("filename", "a.csv").contentType(MediaType.TEXT_PLAIN).content("a,b"))
            .andExpect(status().isUnsupportedMediaType());
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/data-sources/upload").header("Authorization", auth())
                .param("filename", " ").contentType(MediaType.APPLICATION_OCTET_STREAM).content("a,b"))
            .andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/data-query").header("Authorization", auth())
                .contentType(MediaType.TEXT_PLAIN).content("SELECT 1"))
            .andExpect(status().isUnsupportedMediaType());
        assertThat(LAST).isEmpty();
    }
}
