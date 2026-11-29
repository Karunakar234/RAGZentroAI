package ai.ragzentro.gateway.ai;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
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

/** Knowledge/document routes against a REAL local HTTP server standing in for the ai-engine. */
@SpringBootTest(properties = {
    "spring.flyway.enabled=false",
    "spring.datasource.url=jdbc:postgresql://127.0.0.1:1/unreachable",
    "ragz.security.api-key=" + KnowledgeProxyTest.KEY,
    "ragz.ai-engine.internal-token=internal-secret-token",
})
class KnowledgeProxyTest {

    static final String KEY = "test-api-key-0123456789-abcdefghijkl";
    static final String KB = "5b2f7c1e-8a6b-4c3d-9e0f-1a2b3c4d5e6f";
    static final Map<String, String> LAST = new ConcurrentHashMap<>();
    static final Map<String, byte[]> BODY = new ConcurrentHashMap<>();
    static final HttpServer ENGINE = startEngine();

    static HttpServer startEngine() {
        try {
            HttpServer s = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            s.createContext("/", ex -> {
                LAST.clear();
                LAST.put("method", ex.getRequestMethod());
                LAST.put("uri", ex.getRequestURI().getRawPath()
                    + (ex.getRequestURI().getRawQuery() == null ? "" : "?" + ex.getRequestURI().getRawQuery()));
                BODY.put("body", ex.getRequestBody().readAllBytes());
                ex.getRequestHeaders().forEach((k, v) -> LAST.put("h:" + k.toLowerCase(), String.join(",", v)));
                boolean upload = ex.getRequestURI().getPath().endsWith("/documents") && "POST".equals(ex.getRequestMethod());
                int code = upload ? 202 : 200;
                boolean image = ex.getRequestURI().getPath().contains("/assets/");
                byte[] bytes = image ? new byte[] {(byte) 0x89, 'P', 'N', 'G', 1, 2, 3}
                    : ("{\"ok\":true,\"bytes\":" + BODY.get("body").length + "}").getBytes(StandardCharsets.UTF_8);
                ex.getResponseHeaders().set("Content-Type", image ? "image/png" : "application/json");
                ex.sendResponseHeaders(code, bytes.length);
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
        BODY.clear();
    }

    private static String auth() {
        return "Bearer " + KEY;
    }

    @Test
    void requiresAuthentication() throws Exception {
        mvc.perform(get("/api/v1/knowledge-bases")).andExpect(status().isUnauthorized());
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/documents?filename=a.txt")
                .contentType(MediaType.APPLICATION_OCTET_STREAM).content("hi"))
            .andExpect(status().isUnauthorized());
        assertThat(LAST).isEmpty();
    }

    @Test
    void streamsUploadBytesUnchangedWithEncodedFilename() throws Exception {
        byte[] file = new byte[300_000];
        for (int i = 0; i < file.length; i++) {
            file[i] = (byte) (i % 251);
        }
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/documents")
                .param("filename", "Q3 report & notes.pdf")
                .header("Authorization", auth())
                .header("X-Organization-ID", "11111111-1111-1111-1111-111111111111")  // ignored
                .contentType(MediaType.APPLICATION_OCTET_STREAM).content(file))
            .andExpect(status().isAccepted())
            .andExpect(content().string(containsString("\"bytes\":300000")));
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases/" + KB + "/documents?filename=Q3+report+%26+notes.pdf");
        assertThat(LAST.get("h:content-type")).isEqualTo("application/octet-stream");
        assertThat(LAST.get("h:x-organization-id")).isEqualTo("00000000-0000-0000-0000-000000000001");
        assertThat(LAST.get("h:x-internal-token")).isEqualTo("internal-secret-token");
        assertThat(BODY.get("body")).isEqualTo(file);
    }

    @Test
    void rejectsBadUploadsBeforeForwarding() throws Exception {
        String url = "/api/v1/knowledge-bases/" + KB + "/documents";
        mvc.perform(post(url).param("filename", "a.txt").header("Authorization", auth())
                .contentType(MediaType.TEXT_PLAIN).content("hi"))
            .andExpect(status().isUnsupportedMediaType());
        mvc.perform(post(url).param("filename", "a.txt").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_OCTET_STREAM))
            .andExpect(status().isLengthRequired());
        mvc.perform(post(url).param("filename", " ").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_OCTET_STREAM).content("hi"))
            .andExpect(status().isBadRequest());
        mvc.perform(post(url).param("filename", "x".repeat(256)).header("Authorization", auth())
                .contentType(MediaType.APPLICATION_OCTET_STREAM).content("hi"))
            .andExpect(status().isBadRequest());
        mvc.perform(post(url).header("Authorization", auth())
                .contentType(MediaType.APPLICATION_OCTET_STREAM).content("hi"))
            .andExpect(status().isBadRequest());  // filename missing
        mvc.perform(post("/api/v1/knowledge-bases/not-a-uuid/documents").param("filename", "a.txt")
                .header("Authorization", auth()).contentType(MediaType.APPLICATION_OCTET_STREAM).content("hi"))
            .andExpect(status().isBadRequest());
        byte[] tooBig = new byte[(int) KnowledgeController.MAX_UPLOAD_BYTES + 1];
        mvc.perform(post(url).param("filename", "big.txt").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_OCTET_STREAM).content(tooBig))
            .andExpect(status().isPayloadTooLarge());
        assertThat(LAST).as("nothing was forwarded").isEmpty();
    }

    @Test
    void forwardsEveryAllowListedRoute() throws Exception {
        String doc = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
        mvc.perform(get("/api/v1/knowledge-bases").header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases");
        mvc.perform(post("/api/v1/knowledge-bases").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"Docs\"}"))
            .andExpect(status().isOk());
        assertThat(new String(BODY.get("body"), StandardCharsets.UTF_8)).isEqualTo("{\"name\":\"Docs\"}");
        mvc.perform(get("/api/v1/knowledge-bases/" + KB).header("Authorization", auth())).andExpect(status().isOk());
        mvc.perform(patch("/api/v1/knowledge-bases/" + KB).header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"retrieval_strategy\":\"keyword\"}"))
            .andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("PATCH");
        assertThat(new String(BODY.get("body"), StandardCharsets.UTF_8)).isEqualTo("{\"retrieval_strategy\":\"keyword\"}");
        mvc.perform(get("/api/v1/knowledge-bases/" + KB + "/documents").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases/" + KB + "/documents");
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/search").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{\"query\":\"q\"}"))
            .andExpect(status().isOk());
        mvc.perform(get("/api/v1/documents/" + doc).header("Authorization", auth())).andExpect(status().isOk());
        mvc.perform(get("/api/v1/documents/" + doc + "/chunks?limit=20&offset=40").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/documents/" + doc + "/chunks?limit=20&offset=40");
        mvc.perform(post("/api/v1/documents/" + doc + "/reindex").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("POST");
        mvc.perform(delete("/api/v1/documents/" + doc).header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("method")).isEqualTo("DELETE");
        mvc.perform(delete("/api/v1/knowledge-bases/" + KB).header("Authorization", auth())).andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/knowledge-bases/" + KB);
    }

    @Test
    void imagesAreForwardedAsPngWithASandboxPolicy() throws Exception {
        String doc = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
        String asset = "9e0f1a2b-3c4d-4e5f-8a6b-7c8d9e0f1a2b";
        mvc.perform(get("/api/v1/documents/" + doc + "/assets").header("Authorization", auth()))
            .andExpect(status().isOk());
        assertThat(LAST.get("uri")).isEqualTo("/v1/documents/" + doc + "/assets");
        byte[] png = mvc.perform(get("/api/v1/documents/" + doc + "/assets/" + asset).header("Authorization", auth()))
            .andExpect(status().isOk())
            .andExpect(header().string("Content-Type", "image/png"))
            .andExpect(header().string("Content-Security-Policy", "default-src 'none'; sandbox"))
            .andExpect(header().string("X-Content-Type-Options", "nosniff"))
            .andReturn().getResponse().getContentAsByteArray();
        assertThat(png).containsExactly((byte) 0x89, 'P', 'N', 'G', 1, 2, 3);
        assertThat(LAST.get("uri")).isEqualTo("/v1/documents/" + doc + "/assets/" + asset);
        mvc.perform(get("/api/v1/documents/" + doc + "/assets/../../etc").header("Authorization", auth()))
            .andExpect(status().is4xxClientError());
        mvc.perform(get("/api/v1/documents/" + doc + "/assets/nope").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
    }

    @Test
    void validatesIdsAndPaging() throws Exception {
        mvc.perform(get("/api/v1/documents/not-a-uuid").header("Authorization", auth())).andExpect(status().isBadRequest());
        mvc.perform(patch("/api/v1/knowledge-bases/not-a-uuid").header("Authorization", auth())
                .contentType(MediaType.APPLICATION_JSON).content("{}"))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/documents/" + KB + "/chunks?limit=500").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/documents/" + KB + "/chunks?offset=-1").header("Authorization", auth()))
            .andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/knowledge-bases/" + KB + "/search").header("Authorization", auth())
                .contentType(MediaType.TEXT_PLAIN).content("q"))
            .andExpect(status().isUnsupportedMediaType());
        assertThat(LAST).isEmpty();
    }
}
