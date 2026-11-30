package ai.ragzentro.gateway.keys;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Organization API keys (V15). A key reads {@code rgz_<organization id, 32 hex>_<40 random base62>}. Only its
 * SHA-256 digest is stored. Every query runs inside a transaction that first sets {@code app.current_org}, so
 * row-level security scopes it: the organization named in a presented key is only a hint, a key that names
 * another organization simply matches nothing.
 *
 * <p>Successful lookups are cached for {@link #CACHE_TTL}; a revoke clears this instance's cache at once, other
 * gateway instances stop accepting the key within the TTL.
 */
@Component
public class ApiKeyStore {

    static final Duration CACHE_TTL = Duration.ofSeconds(30);
    static final Duration TOUCH_EVERY = Duration.ofMinutes(1);
    static final Pattern FORMAT = Pattern.compile("^rgz_([0-9a-f]{32})_([0-9A-Za-z]{40})$");
    private static final String ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
    private static final Logger LOG = LoggerFactory.getLogger(ApiKeyStore.class);

    private final JdbcTemplate jdbc;
    private final TransactionTemplate tx;
    private final SecureRandom random = new SecureRandom();
    private final Map<String, Cached> cache = new ConcurrentHashMap<>();
    private final Clock clock;

    @Autowired
    public ApiKeyStore(JdbcTemplate jdbc, TransactionTemplate tx) {
        this(jdbc, tx, Clock.systemUTC());
    }

    ApiKeyStore(JdbcTemplate jdbc, TransactionTemplate tx, Clock clock) {
        this.jdbc = jdbc;
        this.tx = tx;
        this.clock = clock;
    }

    /** A key's public record; the secret is never part of it. */
    public record ApiKey(UUID id, String name, String hint, String createdBy, Instant createdAt, Instant expiresAt,
                         Instant lastUsedAt, Instant revokedAt) {
        public String status(Instant now) {
            if (revokedAt != null) {
                return "revoked";
            }
            return expiresAt != null && !expiresAt.isAfter(now) ? "expired" : "active";
        }
    }

    /** A newly created key: the only time the secret is available. */
    public record Created(ApiKey key, String secret) {
        @Override
        public String toString() {
            return "Created[key=" + key + ", secret=***]";
        }
    }

    /** Who a valid key authenticates. */
    public record Identity(UUID organizationId, UUID keyId) {
        public String credential() {
            return "key-" + keyId.toString().substring(0, 8);
        }
    }

    private record Cached(Identity identity, Instant until) {
    }

    private static final RowMapper<ApiKey> ROW = (rs, i) -> new ApiKey(
        rs.getObject("id", UUID.class), rs.getString("name"), rs.getString("hint"), rs.getString("created_by"),
        instant(rs.getTimestamp("created_at")), instant(rs.getTimestamp("expires_at")),
        instant(rs.getTimestamp("last_used_at")), instant(rs.getTimestamp("revoked_at")));

    private static Instant instant(Timestamp t) {
        return t == null ? null : t.toInstant();
    }

    static byte[] sha256(String value) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    static boolean looksLikeKey(String presented) {
        return presented.startsWith("rgz_");
    }

    private <T> T inOrg(UUID org, java.util.function.Supplier<T> work) {
        return tx.execute(status -> {
            jdbc.queryForObject("SELECT set_config('app.current_org', ?, true)", String.class, org.toString());
            return work.get();
        });
    }

    public Created create(UUID org, String name, String createdBy, Instant expiresAt) {
        StringBuilder secret = new StringBuilder(40);
        for (int i = 0; i < 40; i++) {
            secret.append(ALPHABET.charAt(random.nextInt(ALPHABET.length())));
        }
        String key = "rgz_" + org.toString().replace("-", "") + "_" + secret;
        String hint = secret.substring(36);
        ApiKey row = inOrg(org, () -> jdbc.queryForObject(
            """
            INSERT INTO api_keys (organization_id, name, key_hash, hint, created_by, expires_at)
            VALUES (?, ?, ?, ?, ?, ?)
            RETURNING id, name, hint, created_by, created_at, expires_at, last_used_at, revoked_at""",
            ROW, org, name, sha256(key), hint, createdBy, expiresAt == null ? null : Timestamp.from(expiresAt)));
        return new Created(row, key);
    }

    public List<ApiKey> list(UUID org) {
        return inOrg(org, () -> jdbc.query(
            "SELECT id, name, hint, created_by, created_at, expires_at, last_used_at, revoked_at FROM api_keys "
                + "ORDER BY created_at DESC LIMIT 200", ROW));
    }

    /** Revoke a key of this organization. Returns false if there is no such (unrevoked) key. */
    public boolean revoke(UUID org, UUID id) {
        Integer n = inOrg(org, () -> jdbc.update(
            "UPDATE api_keys SET revoked_at = now() WHERE id = ? AND revoked_at IS NULL", id));
        cache.values().removeIf(c -> c.identity().keyId().equals(id));
        return n != null && n > 0;
    }

    /** The identity behind a presented key, or empty for anything unknown, revoked, expired or malformed. */
    public Optional<Identity> authenticate(String presented) {
        Matcher m = FORMAT.matcher(presented);
        if (!m.matches()) {
            return Optional.empty();
        }
        byte[] digest = sha256(presented);
        String cacheKey = HexFormat.of().formatHex(digest);
        Instant now = clock.instant();
        Cached hit = cache.get(cacheKey);
        if (hit != null && hit.until().isAfter(now)) {
            return Optional.of(hit.identity());
        }
        UUID org = UUID.fromString(m.group(1).replaceFirst("(.{8})(.{4})(.{4})(.{4})(.{12})", "$1-$2-$3-$4-$5"));
        try {
            Optional<Identity> found = inOrg(org, () -> {
                List<Map<String, Object>> rows = jdbc.queryForList(
                    "SELECT id, last_used_at FROM api_keys WHERE key_hash = ? AND revoked_at IS NULL "
                        + "AND (expires_at IS NULL OR expires_at > now())", (Object) digest);
                if (rows.isEmpty()) {
                    return Optional.<Identity>empty();
                }
                UUID id = (UUID) rows.get(0).get("id");
                Timestamp last = (Timestamp) rows.get(0).get("last_used_at");
                if (last == null || last.toInstant().plus(TOUCH_EVERY).isBefore(now)) {
                    jdbc.update("UPDATE api_keys SET last_used_at = now() WHERE id = ?", id);
                }
                return Optional.of(new Identity(org, id));
            });
            found.ifPresent(identity -> cache.put(cacheKey, new Cached(identity, now.plus(CACHE_TTL))));
            if (cache.size() > 10_000) {
                cache.clear();  // bounded: a flood of distinct valid keys only costs extra lookups
            }
            return found;
        } catch (RuntimeException e) {
            // fail closed: the database being unavailable must never let a key through
            LOG.warn("API key lookup failed: {}", e.getClass().getSimpleName());
            return Optional.empty();
        }
    }
}
