package ai.ragzentro.gateway.config;

import java.time.Duration;
import java.util.List;
import java.util.UUID;

import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * Typed application settings bound from the {@code ragz.*} namespace.
 *
 * <p>Records here must keep a SINGLE constructor: Spring Boot binds through it, and an extra
 * convenience constructor makes binding fail ("No default constructor found").
 */
@ConfigurationProperties(prefix = "ragz")
public record RagzProperties(String version, String environment, AiEngine aiEngine, Web web, Security security) {

    /** Until OIDC lands (v0.18) every authenticated caller acts for this organization (seeded by V2). */
    public static final UUID DEFAULT_ORGANIZATION_ID = UUID.fromString("00000000-0000-0000-0000-000000000001");

    public RagzProperties {
        version = version == null ? "unknown" : version;
        environment = environment == null || environment.isBlank() ? "development" : environment;
        aiEngine = aiEngine == null ? new AiEngine(null, null, null, null) : aiEngine;
        web = web == null ? new Web(null) : web;
        security = security == null ? new Security(null, false) : security;
    }

    public boolean isProduction() {
        return "production".equalsIgnoreCase(environment);
    }

    /** Connection to services/ai-engine. The token is never logged or returned in responses. */
    public record AiEngine(String baseUrl, String internalToken, Duration timeout, Duration requestTimeout) {
        public AiEngine {
            baseUrl = baseUrl == null ? "http://localhost:8001" : baseUrl.replaceAll("/+$", "");
            internalToken = internalToken == null ? "" : internalToken;
            timeout = timeout == null ? Duration.ofSeconds(3) : timeout;
            requestTimeout = requestTimeout == null ? Duration.ofMinutes(5) : requestTimeout;
        }

        @Override
        public String toString() {
            return "AiEngine[baseUrl=" + baseUrl + ", internalToken=***, timeout=" + timeout + "]";
        }
    }

    public record Web(List<String> allowedOrigins) {
        public Web {
            allowedOrigins = allowedOrigins == null ? List.of("http://localhost:3000") : List.copyOf(allowedOrigins);
        }
    }

    /**
     * Authentication placeholder until OIDC (v0.18).
     *
     * @param apiKey  bootstrap API key accepted as {@code Authorization: Bearer <key>} (>= 32 chars). Blank = disabled.
     * @param devOpen feature flag: treat unauthenticated API calls as the default organization. Development
     *                only. The application refuses to start with it in production.
     */
    public record Security(String apiKey, boolean devOpen) {
        public Security {
            apiKey = apiKey == null ? "" : apiKey.trim();
        }

        @Override
        public String toString() {
            return "Security[apiKey=" + (apiKey.isEmpty() ? "unset" : "***") + ", devOpen=" + devOpen + "]";
        }
    }
}
