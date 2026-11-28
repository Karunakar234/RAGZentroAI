package ai.ragzentro.gateway;

import static org.assertj.core.api.Assertions.assertThat;

import java.sql.Connection;
import java.sql.ResultSet;

import javax.sql.DataSource;

import ai.ragzentro.gateway.health.ComponentHealth;
import ai.ragzentro.gateway.health.DatabaseProbe;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

/**
 * Runs Flyway against a REAL PostgreSQL + pgvector (CI provides one as a service container).
 * Skipped unless RAGZ_IT_DB_JDBC_URL is set, e.g. jdbc:postgresql://localhost:5432/ragzentro_it
 */
@EnabledIfEnvironmentVariable(named = "RAGZ_IT_DB_JDBC_URL", matches = ".+")
@SpringBootTest(properties = "ragz.ai-engine.base-url=http://127.0.0.1:1")
class DatabaseIntegrationTest {

    @DynamicPropertySource
    static void db(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", () -> System.getenv("RAGZ_IT_DB_JDBC_URL"));
        registry.add("spring.datasource.username", () -> System.getenv().getOrDefault("RAGZ_IT_DB_USER", "postgres"));
        registry.add("spring.datasource.password", () -> System.getenv().getOrDefault("RAGZ_IT_DB_PASSWORD", "postgres"));
        registry.add("spring.flyway.user", () -> System.getenv().getOrDefault("RAGZ_IT_DB_MIGRATION_USER", "postgres"));
        registry.add("spring.flyway.password",
            () -> System.getenv().getOrDefault("RAGZ_IT_DB_MIGRATION_PASSWORD", "postgres"));
    }

    @Autowired
    private DataSource dataSource;

    @Autowired
    private DatabaseProbe databaseProbe;

    @Test
    void flywayAppliedBaselineAndDatabaseIsHealthy() throws Exception {
        try (Connection c = dataSource.getConnection();
             ResultSet rs = c.createStatement().executeQuery(
                 "SELECT count(*) FROM flyway_schema_history WHERE version = '1' AND success")) {
            rs.next();
            assertThat(rs.getInt(1)).isEqualTo(1);
        }
        try (Connection c = dataSource.getConnection();
             ResultSet rs = c.createStatement().executeQuery(
                 "SELECT count(*) FROM flyway_schema_history WHERE success")) {
            rs.next();
            assertThat(rs.getInt(1)).as("V1..V3 applied").isGreaterThanOrEqualTo(3);
        }
        ComponentHealth health = databaseProbe.check();
        assertThat(health.status()).isEqualTo(ComponentHealth.Status.UP);
        assertThat(health.details()).containsKey("pgvector");
    }
}
