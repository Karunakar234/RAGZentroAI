package ai.ragzentro.gateway.security;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.concurrent.atomic.AtomicReference;

import ai.ragzentro.gateway.config.RagzProperties;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;

class ApiKeyAuthenticationFilterTest {

    private static final String KEY = "k".repeat(40);

    private static RagzProperties props(String env, String key, boolean devOpen) {
        return new RagzProperties("t", env, null, null, new RagzProperties.Security(key, devOpen));
    }

    private static Authentication run(ApiKeyAuthenticationFilter filter, String authorization) throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest("GET", "/api/v1/models");
        if (authorization != null) {
            req.addHeader("Authorization", authorization);
        }
        AtomicReference<Authentication> seen = new AtomicReference<>();
        filter.doFilter(req, new MockHttpServletResponse(), new MockFilterChain() {
            @Override
            public void doFilter(jakarta.servlet.ServletRequest r, jakarta.servlet.ServletResponse s) {
                seen.set(SecurityContextHolder.getContext().getAuthentication());
            }
        });
        SecurityContextHolder.clearContext();
        return seen.get();
    }

    @AfterEach
    void clear() {
        SecurityContextHolder.clearContext();
    }

    @Test
    void validKeyAuthenticatesAsDefaultOrganization() throws Exception {
        Authentication auth = run(new ApiKeyAuthenticationFilter(props("development", KEY, false)), "Bearer " + KEY);
        assertThat(auth).isNotNull();
        TenantPrincipal p = (TenantPrincipal) auth.getPrincipal();
        assertThat(p.organizationId()).isEqualTo(RagzProperties.DEFAULT_ORGANIZATION_ID);
        assertThat(p.credential()).isEqualTo("api-key");
    }

    @Test
    void wrongMissingOrDisabledKeysDoNotAuthenticate() throws Exception {
        var filter = new ApiKeyAuthenticationFilter(props("development", KEY, false));
        assertThat(run(filter, "Bearer " + KEY + "x")).isNull();
        assertThat(run(filter, null)).isNull();
        var disabled = new ApiKeyAuthenticationFilter(props("development", "", false));
        assertThat(run(disabled, "Bearer ")).isNull();
        assertThat(run(disabled, "Bearer anything")).isNull();
    }

    @Test
    void devOpenOnlyAppliesWithoutCredentialsAndNeverInProduction() throws Exception {
        var open = new ApiKeyAuthenticationFilter(props("development", KEY, true));
        assertThat(((TenantPrincipal) run(open, null).getPrincipal()).credential()).isEqualTo("dev-open");
        assertThat(run(open, "Bearer wrong")).as("a wrong key is not downgraded to dev-open").isNull();
        assertThatThrownBy(() -> new ApiKeyAuthenticationFilter(props("production", KEY, true)))
            .isInstanceOf(IllegalStateException.class).hasMessageContaining("production");
    }

    @Test
    void shortKeysAreRejectedAtStartup() {
        assertThatThrownBy(() -> new ApiKeyAuthenticationFilter(props("development", "too-short", false)))
            .isInstanceOf(IllegalStateException.class).hasMessageContaining("32");
    }

    @Test
    void secretsAreMaskedInToString() {
        assertThat(new RagzProperties.Security(KEY, false).toString()).doesNotContain(KEY).contains("***");
    }
}
