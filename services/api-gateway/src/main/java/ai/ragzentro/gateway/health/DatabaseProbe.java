package ai.ragzentro.gateway.health;

import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.Map;

import javax.sql.DataSource;

import org.springframework.stereotype.Component;

/** PostgreSQL is required. pgvector must be installed (applied by the V1 migration). */
@Component
public class DatabaseProbe implements HealthProbe {

    private final DataSource dataSource;

    public DatabaseProbe(DataSource dataSource) {
        this.dataSource = dataSource;
    }

    @Override
    public ComponentHealth check() {
        long start = System.nanoTime();
        try (Connection conn = dataSource.getConnection(); Statement st = conn.createStatement()) {
            st.setQueryTimeout(2);
            try (ResultSet rs = st.executeQuery("SELECT extversion FROM pg_extension WHERE extname = 'vector'")) {
                long ms = (System.nanoTime() - start) / 1_000_000;
                if (!rs.next()) {
                    return new ComponentHealth("database", ComponentHealth.Status.DOWN, true, ms,
                        Map.of("error", "pgvector extension missing"));
                }
                return new ComponentHealth("database", ComponentHealth.Status.UP, true, ms, Map.of("pgvector", rs.getString(1)));
            }
        } catch (Exception e) {
            return ComponentHealth.down("database", true, (System.nanoTime() - start) / 1_000_000, e);
        }
    }
}
