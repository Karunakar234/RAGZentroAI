package ai.ragzentro.gateway;

import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.not;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.options;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import ai.ragzentro.gateway.web.CorrelationIdFilter;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

/**
 * Full application context with NO database and NO ai-engine available: proves the gateway starts,
 * enforces deny-by-default security, and reports dependency failures without leaking internals.
 */
@SpringBootTest(properties = {
    "spring.flyway.enabled=false",
    "spring.datasource.url=jdbc:postgresql://127.0.0.1:1/unreachable",
    "spring.datasource.password=do-not-leak-me",
    "ragz.ai-engine.base-url=http://127.0.0.1:1",
    "ragz.ai-engine.timeout=500ms",
    "ragz.web.allowed-origins=http://localhost:3000"
})
class ApiSecurityTest {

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
    }

    @Test
    void healthIsPublicAndReportsDependencyFailuresSafely() throws Exception {
        mvc.perform(get("/api/v1/health").header("X-Correlation-ID", "test-corr-0001"))
            .andExpect(status().isServiceUnavailable())
            .andExpect(header().string("X-Correlation-ID", "test-corr-0001"))
            .andExpect(header().string("Cache-Control", containsString("no-store")))
            .andExpect(jsonPath("$.service").value("api-gateway"))
            .andExpect(jsonPath("$.status").value("DOWN"))
            .andExpect(jsonPath("$.components[?(@.name=='database')].status").value("DOWN"))
            .andExpect(jsonPath("$.components[?(@.name=='ai-engine')].status").value("DOWN"))
            .andExpect(content().string(not(containsString("do-not-leak-me"))))
            .andExpect(content().string(not(containsString("127.0.0.1"))));
    }

    @Test
    void everythingElseRequiresAuthentication() throws Exception {
        mvc.perform(get("/api/v1/knowledge-bases")).andExpect(status().isUnauthorized());
        mvc.perform(post("/api/v1/health")).andExpect(status().isUnauthorized());
        mvc.perform(get("/actuator/env")).andExpect(status().isUnauthorized());
        mvc.perform(get("/actuator/beans")).andExpect(status().isUnauthorized());
    }

    @Test
    void securityHeadersArePresent() throws Exception {
        mvc.perform(get("/api/v1/health"))
            .andExpect(header().string("X-Frame-Options", "DENY"))
            .andExpect(header().string("X-Content-Type-Options", "nosniff"))
            .andExpect(header().string("Content-Security-Policy", containsString("frame-ancestors 'none'")));
    }

    @Test
    void openApiDocumentIsPublished() throws Exception {
        mvc.perform(get("/v3/api-docs"))
            .andExpect(status().isOk())
            .andExpect(content().string(containsString("RAGZentro AI API")))
            .andExpect(content().string(containsString("/api/v1/health")));
    }

    @Test
    void livenessProbeIsUpEvenWithoutDependencies() throws Exception {
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());
    }

    @Test
    void corsAllowsConfiguredOriginOnly() throws Exception {
        mvc.perform(options("/api/v1/health")
                .header("Origin", "http://localhost:3000")
                .header("Access-Control-Request-Method", "GET"))
            .andExpect(status().isOk())
            .andExpect(header().string("Access-Control-Allow-Origin", "http://localhost:3000"));

        mvc.perform(options("/api/v1/health")
                .header("Origin", "https://evil.example")
                .header("Access-Control-Request-Method", "GET"))
            .andExpect(status().isForbidden());
    }
}
