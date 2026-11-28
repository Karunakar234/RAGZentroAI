package ai.ragzentro.gateway.security;

import java.util.UUID;

/**
 * The authenticated caller. {@code organizationId} decides which tenant's data every downstream call
 * touches; it is set by the gateway from the credential, never taken from client input.
 */
public record TenantPrincipal(UUID organizationId, String credential) {

    @Override
    public String toString() {
        return "TenantPrincipal[organizationId=" + organizationId + ", credential=" + credential + "]";
    }
}
