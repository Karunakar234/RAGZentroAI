package ai.ragzentro.gateway.keys;

import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

import com.fasterxml.jackson.annotation.JsonProperty;

import ai.ragzentro.gateway.security.TenantPrincipal;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * Organization API keys (v0.15). The secret is returned once, on creation; afterwards a key is shown by name
 * and its last four characters only. Until roles arrive (v0.18) any authenticated caller of the organization
 * may manage its keys.
 */
@RestController
@RequestMapping("/api/v1/api-keys")
@Tag(name = "API keys")
public class ApiKeyController {

    private final ApiKeyStore store;

    public ApiKeyController(ApiKeyStore store) {
        this.store = store;
    }

    public record CreateKey(@NotBlank @Size(max = 80) String name,
                            @JsonProperty("expires_in_days") @Min(1) @Max(3650) Integer expiresInDays) {
    }

    @GetMapping
    @Operation(summary = "List the organization's API keys (never their secrets)")
    public Map<String, List<Map<String, Object>>> list(@AuthenticationPrincipal TenantPrincipal principal) {
        Instant now = Instant.now();
        return Map.of("data", store.list(principal.organizationId()).stream().map(k -> view(k, now)).toList());
    }

    @PostMapping
    @Operation(summary = "Create an API key. The response holds the key once; store it now, it cannot be shown again")
    public ResponseEntity<Map<String, Object>> create(@AuthenticationPrincipal TenantPrincipal principal,
                                                      @Valid @RequestBody CreateKey body) {
        Instant expires = body.expiresInDays() == null ? null : Instant.now().plus(Duration.ofDays(body.expiresInDays()));
        ApiKeyStore.Created created = store.create(principal.organizationId(), body.name().trim(),
            principal.credential(), expires);
        Map<String, Object> out = new java.util.LinkedHashMap<>(view(created.key(), Instant.now()));
        out.put("key", created.secret());
        return ResponseEntity.status(HttpStatus.CREATED).header("Cache-Control", "no-store").body(out);
    }

    @DeleteMapping("/{id}")
    @Operation(summary = "Revoke an API key. Requests using it fail from now on")
    public ResponseEntity<Void> revoke(@AuthenticationPrincipal TenantPrincipal principal, @PathVariable("id") String id) {
        UUID keyId;
        try {
            keyId = UUID.fromString(id);
        } catch (IllegalArgumentException e) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "API key id must be a UUID");
        }
        if (!store.revoke(principal.organizationId(), keyId)) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "No such active API key");
        }
        return ResponseEntity.noContent().build();
    }

    static Map<String, Object> view(ApiKeyStore.ApiKey k, Instant now) {
        Map<String, Object> m = new java.util.LinkedHashMap<>();
        m.put("id", k.id());
        m.put("name", k.name());
        m.put("hint", "…" + k.hint());
        m.put("status", k.status(now));
        m.put("created_by", k.createdBy());
        m.put("created_at", k.createdAt());
        m.put("expires_at", k.expiresAt());
        m.put("last_used_at", k.lastUsedAt());
        m.put("revoked_at", k.revokedAt());
        return m;
    }
}
