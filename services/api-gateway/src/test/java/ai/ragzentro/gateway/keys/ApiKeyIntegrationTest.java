package ai.ragzentro.gateway.keys;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.matchesPattern;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Instant;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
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
 * Organization API keys against REAL PostgreSQL, with the application connecting as the least-privileged
 * {@code ragz_app} role (so row-level security applies). Skipped unless RAGZ_IT_DB_JDBC_URL is set.
 */
@EnabledIfEnvironmentVariable(named = "RAGZ_IT_DB_JDBC_URL", matches = ".+")
@SpringBootTest(properties = {
    "ragz.ai-engine.base-url=http://127.0.0.1:1",
    "ragz.security.api-key=" + ApiKeyIntegrationTest.BOOTSTRAP,
})
class ApiKeyIntegrationTest {

    static final String BOOTSTRAP = "bootstrap-key-0123456789-abcdefghijkl";
    static final String APP_PASSWORD = "ragz_app_it_password";
    static final String URL = System.getenv("RAGZ_IT_DB_JDBC_URL");
    static final String ADMIN = System.getenv().getOrDefault("RAGZ_IT_DB_USER", "postgres");
    static final String ADMIN_PASSWORD = System.getenv().getOrDefault("RAGZ_IT_DB_PASSWORD", "postgres");

    @DynamicPropertySource
    static void db(DynamicPropertyRegistry registry) throws SQLException {
        try (Connection c = DriverManager.getConnection(URL, ADMIN, ADMIN_PASSWORD)) {
            // V3 creates the role NOLOGIN if missing and never changes LOGIN, so create it with a test password first
            c.createStatement().execute("""
                DO $$ BEGIN
                  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ragz_app') THEN
                    CREATE ROLE ragz_app LOGIN NOSUPERUSER NOBYPASSRLS;
                  END IF;
                END $$""");
            c.createStatement().execute("ALTER ROLE ragz_app LOGIN PASSWORD '" + APP_PASSWORD + "'");
        }
        registry.add("spring.datasource.url", () -> URL);
        registry.add("spring.datasource.username", () -> "ragz_app");
        registry.add("spring.datasource.password", () -> APP_PASSWORD);
        registry.add("spring.flyway.user", () -> ADMIN);
        registry.add("spring.flyway.password", () -> ADMIN_PASSWORD);
    }

    @Autowired
    private WebApplicationContext context;

    @Autowired
    private ApiKeyStore store;

    private MockMvc mvc;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(SecurityMockMvcConfigurers.springSecurity()).build();
    }

    private String create(String auth, String name) throws Exception {
        String body = mvc.perform(post("/api/v1/api-keys").header("Authorization", "Bearer " + auth)
                .contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"" + name + "\",\"expires_in_days\":30}"))
            .andExpect(status().isCreated())
            .andExpect(header().string("Cache-Control", "no-store"))
            .andExpect(jsonPath("$.key", matchesPattern("^rgz_0{31}1_[0-9A-Za-z]{40}$")))
            .andExpect(jsonPath("$.status").value("active"))
            .andReturn().getResponse().getContentAsString();
        Matcher m = Pattern.compile("\"key\":\"(rgz_[^\"]+)\"").matcher(body);
        assertThat(m.find()).isTrue();
        return m.group(1);
    }

    @Test
    void aCreatedKeyAuthenticatesUntilRevokedAndIsNeverStoredOrListed() throws Exception {
        String key = create(BOOTSTRAP, "ci-key");
        // the new key works on its own and can list keys; the list shows the hint, never the key
        String listed = mvc.perform(get("/api/v1/api-keys").header("Authorization", "Bearer " + key))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.data[0].hint").value("…" + key.substring(key.length() - 4)))
            .andReturn().getResponse().getContentAsString();
        assertThat(listed).doesNotContain(key.substring(37));
        try (Connection c = DriverManager.getConnection(URL, ADMIN, ADMIN_PASSWORD);
             ResultSet rs = c.createStatement().executeQuery("SELECT encode(key_hash, 'escape') FROM api_keys")) {
            while (rs.next()) {
                assertThat(rs.getString(1)).doesNotContain(key.substring(37));
            }
        }
        // the principal is the key, so audit records name it
        UUID id = store.list(UUID.fromString("00000000-0000-0000-0000-000000000001")).stream()
            .filter(k -> k.name().equals("ci-key")).findFirst().orElseThrow().id();
        assertThat(store.authenticate(key)).get().extracting(ApiKeyStore.Identity::credential)
            .isEqualTo("key-" + id.toString().substring(0, 8));

        mvc.perform(delete("/api/v1/api-keys/" + id).header("Authorization", "Bearer " + BOOTSTRAP))
            .andExpect(status().isNoContent());
        mvc.perform(get("/api/v1/api-keys").header("Authorization", "Bearer " + key)).andExpect(status().isUnauthorized());
        mvc.perform(delete("/api/v1/api-keys/" + id).header("Authorization", "Bearer " + BOOTSTRAP))
            .andExpect(status().isNotFound());
    }

    @Test
    void forgedTamperedAndExpiredKeysAreRejected() throws Exception {
        String key = create(BOOTSTRAP, "tamper");
        String otherOrg = "rgz_" + "0".repeat(31) + "a" + key.substring(36);   // same secret, another organization
        String flipped = key.substring(0, key.length() - 1) + (key.endsWith("A") ? "B" : "A");
        for (String bad : new String[] {otherOrg, flipped, "rgz_short", key + "x", key.toUpperCase()}) {
            mvc.perform(get("/api/v1/api-keys").header("Authorization", "Bearer " + bad)).andExpect(status().isUnauthorized());
        }
        try (Connection c = DriverManager.getConnection(URL, ADMIN, ADMIN_PASSWORD)) {
            c.createStatement().execute(
                "UPDATE api_keys SET created_at = now() - interval '2 days', expires_at = now() - interval '1 day' "
                    + "WHERE name = 'tamper'");
        }
        String expired = create(BOOTSTRAP, "expired-check");  // a fresh key still works
        mvc.perform(get("/api/v1/api-keys").header("Authorization", "Bearer " + expired)).andExpect(status().isOk());
        // the cache holds the first key for at most 30 s; a fresh store instance sees the expiry at once
        ApiKeyStore fresh = new ApiKeyStore(context.getBean(org.springframework.jdbc.core.JdbcTemplate.class),
            context.getBean(org.springframework.transaction.support.TransactionTemplate.class));
        assertThat(fresh.authenticate(key)).isEmpty();
        mvc.perform(get("/api/v1/api-keys").header("Authorization", "Bearer " + BOOTSTRAP))
            .andExpect(jsonPath("$.data[?(@.name == 'tamper')].status").value("expired"));
    }

    @Test
    void keysAreScopedToTheirOrganizationByRowLevelSecurity() throws Exception {
        UUID other = UUID.randomUUID();
        try (Connection c = DriverManager.getConnection(URL, ADMIN, ADMIN_PASSWORD)) {
            c.createStatement().execute("INSERT INTO organizations (id, name, slug) VALUES ('" + other + "', 'other', 'o-"
                + other.toString().substring(0, 18) + "')");
        }
        ApiKeyStore.Created otherKey = store.create(other, "other-org", "test", null);
        assertThat(otherKey.secret()).startsWith("rgz_" + other.toString().replace("-", "") + "_");
        // the other organization's key lists only its own keys
        mvc.perform(get("/api/v1/api-keys").header("Authorization", "Bearer " + otherKey.secret()))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.data", hasSize(1)))
            .andExpect(jsonPath("$.data[0].name").value("other-org"));
        // and cannot revoke the default organization's keys
        UUID mine = store.create(UUID.fromString("00000000-0000-0000-0000-000000000001"), "mine", "test", null).key().id();
        mvc.perform(delete("/api/v1/api-keys/" + mine).header("Authorization", "Bearer " + otherKey.secret()))
            .andExpect(status().isNotFound());
        assertThat(store.list(other)).extracting(ApiKeyStore.ApiKey::name).containsExactly("other-org");
        assertThat(Instant.now()).isNotNull();
    }

    @Test
    void inputIsValidated() throws Exception {
        mvc.perform(post("/api/v1/api-keys").header("Authorization", "Bearer " + BOOTSTRAP)
                .contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"\"}"))
            .andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/api-keys").header("Authorization", "Bearer " + BOOTSTRAP)
                .contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"x\",\"expires_in_days\":0}"))
            .andExpect(status().isBadRequest());
        mvc.perform(delete("/api/v1/api-keys/not-a-uuid").header("Authorization", "Bearer " + BOOTSTRAP))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/api-keys")).andExpect(status().isUnauthorized());
    }
}
