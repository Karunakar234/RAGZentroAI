package ai.ragzentro.gateway.config;

import java.util.List;

import ai.ragzentro.gateway.keys.ApiKeyStore;
import ai.ragzentro.gateway.security.ApiKeyAuthenticationFilter;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.userdetails.UserDetailsService;
import org.springframework.security.provisioning.InMemoryUserDetailsManager;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.AnonymousAuthenticationFilter;
import org.springframework.security.web.authentication.HttpStatusEntryPoint;
import org.springframework.web.cors.CorsConfiguration;
import org.springframework.web.cors.CorsConfigurationSource;
import org.springframework.web.cors.UrlBasedCorsConfigurationSource;

/**
 * Deny-by-default security.
 *
 * <p>Public: health and API documentation. Everything else requires authentication; v0.2 accepts a
 * bootstrap API key (see {@link ApiKeyAuthenticationFilter}) until OAuth2/OIDC lands in v0.18. The API is stateless and does not
 * use cookies, so CSRF protection is not applicable and is disabled.
 */
@Configuration
public class SecurityConfig {

    static final String[] PUBLIC_GET = {
        "/api/v1/health", "/actuator/health", "/actuator/health/**", "/actuator/info",
        "/v3/api-docs", "/v3/api-docs/**", "/swagger-ui.html", "/swagger-ui/**"
    };

    @Bean
    SecurityFilterChain apiSecurity(HttpSecurity http, RagzProperties props, ApiKeyStore keys) throws Exception {
        http
            .csrf(AbstractHttpConfigurer::disable)
            // withDefaults() resolves the bean NAMED "corsConfigurationSource" (below). Injecting by type is
            // ambiguous: Spring MVC's mvcHandlerMappingIntrospector also implements CorsConfigurationSource.
            .cors(Customizer.withDefaults())
            .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
            .httpBasic(AbstractHttpConfigurer::disable)
            .formLogin(AbstractHttpConfigurer::disable)
            .logout(AbstractHttpConfigurer::disable)
            .headers(h -> h
                .contentSecurityPolicy(csp -> csp.policyDirectives(
                    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
                        + "script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'"))
                .frameOptions(f -> f.deny()))
            .exceptionHandling(e -> e.authenticationEntryPoint(new HttpStatusEntryPoint(HttpStatus.UNAUTHORIZED)))
            // Constructed here (not a @Component) so it runs only inside the security chain.
            .addFilterBefore(new ApiKeyAuthenticationFilter(props, keys), AnonymousAuthenticationFilter.class)
            .authorizeHttpRequests(a -> a
                .requestMatchers(HttpMethod.OPTIONS, "/**").permitAll()
                .requestMatchers(HttpMethod.GET, PUBLIC_GET).permitAll()
                // v0.16 signed workflow webhooks: authenticated by their HMAC signature in the ai-engine
                .requestMatchers(HttpMethod.POST, "/api/v1/hooks/*/*").permitAll()
                .anyRequest().authenticated());
        return http.build();
    }

    /** Explicit empty user store: prevents Spring Boot from generating and logging a default password. */
    @Bean
    UserDetailsService noLocalUsers() {
        return new InMemoryUserDetailsManager();
    }

    @Bean
    CorsConfigurationSource corsConfigurationSource(RagzProperties props) {
        CorsConfiguration config = new CorsConfiguration();
        config.setAllowedOrigins(props.web().allowedOrigins());
        config.setAllowedMethods(List.of("GET", "POST", "PUT", "PATCH", "DELETE"));
        config.setAllowedHeaders(List.of("Authorization", "Content-Type", "X-Correlation-ID"));
        config.setExposedHeaders(List.of("X-Correlation-ID"));
        config.setAllowCredentials(false);
        config.setMaxAge(3600L);
        UrlBasedCorsConfigurationSource source = new UrlBasedCorsConfigurationSource();
        source.registerCorsConfiguration("/api/**", config);
        return source;
    }
}
