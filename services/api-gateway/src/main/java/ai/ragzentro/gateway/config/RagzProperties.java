package ai.ragzentro.gateway.config;

import java.time.Duration;
import java.util.List;

import org.springframework.boot.context.properties.ConfigurationProperties;

/** Typed application settings bound from the {@code ragz.*} namespace. */
@ConfigurationProperties(prefix = "ragz")
public record RagzProperties(String version, AiEngine aiEngine, Web web) {

    public RagzProperties {
        version = version == null ? "unknown" : version;
        aiEngine = aiEngine == null ? new AiEngine(null, null, null) : aiEngine;
        web = web == null ? new Web(null) : web;
    }

    /** Connection to services/ai-engine. The token is never logged or returned in responses. */
    public record AiEngine(String baseUrl, String internalToken, Duration timeout) {
        public AiEngine {
            baseUrl = baseUrl == null ? "http://localhost:8001" : baseUrl.replaceAll("/+$", "");
            internalToken = internalToken == null ? "" : internalToken;
            timeout = timeout == null ? Duration.ofSeconds(3) : timeout;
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
}
