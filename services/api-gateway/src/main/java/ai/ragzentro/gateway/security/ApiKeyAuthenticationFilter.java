package ai.ragzentro.gateway.security;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.List;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import ai.ragzentro.gateway.config.RagzProperties;
import ai.ragzentro.gateway.keys.ApiKeyStore;

import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Authenticates {@code Authorization: Bearer <api-key>}: the configured bootstrap key, or an organization key
 * created through {@code /api/v1/api-keys} (v0.15, looked up by digest under that organization's RLS).
 *
 * <p>Only the SHA-256 digest of the configured key is kept in memory, and presented keys are compared
 * in constant time. A wrong or missing key leaves the request unauthenticated, so the security chain
 * answers 401. When the {@code dev-open} flag is on (development only), requests WITHOUT any credential
 * act as the default organization. A wrong key is still rejected.
 */
public class ApiKeyAuthenticationFilter extends OncePerRequestFilter {

    static final int MIN_KEY_LENGTH = 32;
    private static final String BEARER = "Bearer ";

    private final byte[] keyDigest;  // null when API keys are disabled
    private final boolean devOpen;
    private final ApiKeyStore keys;  // null in tests that only use the bootstrap key

    public ApiKeyAuthenticationFilter(RagzProperties props) {
        this(props, null);
    }

    public ApiKeyAuthenticationFilter(RagzProperties props, ApiKeyStore keys) {
        this.keys = keys;
        RagzProperties.Security security = props.security();
        if (security.devOpen() && props.isProduction()) {
            throw new IllegalStateException("ragz.security.dev-open must not be enabled in production");
        }
        if (!security.apiKey().isEmpty() && security.apiKey().length() < MIN_KEY_LENGTH) {
            throw new IllegalStateException("ragz.security.api-key must be at least " + MIN_KEY_LENGTH + " characters");
        }
        this.keyDigest = security.apiKey().isEmpty() ? null : sha256(security.apiKey());
        this.devOpen = security.devOpen();
    }

    static byte[] sha256(String value) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String header = request.getHeader("Authorization");
        if (header != null && header.startsWith(BEARER)) {
            String presented = header.substring(BEARER.length()).trim();
            if (keyDigest != null && MessageDigest.isEqual(keyDigest, sha256(presented))) {
                authenticate(new TenantPrincipal(RagzProperties.DEFAULT_ORGANIZATION_ID, "api-key"));
            } else if (keys != null && presented.startsWith("rgz_")) {
                keys.authenticate(presented).ifPresent(
                    id -> authenticate(new TenantPrincipal(id.organizationId(), id.credential())));
            }
            // A presented-but-wrong key is never downgraded to dev-open access.
        } else if (header == null && devOpen) {
            authenticate(new TenantPrincipal(RagzProperties.DEFAULT_ORGANIZATION_ID, "dev-open"));
        }
        chain.doFilter(request, response);
    }

    private static void authenticate(TenantPrincipal principal) {
        var auth = new UsernamePasswordAuthenticationToken(principal, null, List.of(new SimpleGrantedAuthority("ROLE_API")));
        SecurityContextHolder.getContext().setAuthentication(auth);
    }
}
