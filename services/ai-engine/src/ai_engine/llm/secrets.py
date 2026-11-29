"""Encryption of provider API keys at rest (AES-256-GCM).

The associated data binds each ciphertext to its organization and provider name, so a
ciphertext copied into another tenant's row (or another provider) fails to decrypt.
"""

import os
from dataclasses import dataclass
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class SecretsUnavailable(Exception):
    """No encryption key is configured, so API keys can't be stored or used."""


class SecretDecryptionError(Exception):
    """Ciphertext was tampered with, bound to a different owner, or the key changed."""


@dataclass(frozen=True)
class EncryptedSecret:
    ciphertext: bytes
    nonce: bytes
    hint: str


def _aad(organization_id: UUID, provider_name: str, purpose: str = "provider-key") -> bytes:
    return f"ragz:{purpose}:{organization_id}:{provider_name}".encode()


def hint_for(secret: str) -> str:
    """Show only the last 4 characters, and only when the key is long enough to stay secret."""
    return "…" + secret[-4:] if len(secret) >= 12 else "…"


class SecretBox:
    def __init__(self, key: bytes | None) -> None:
        if key is not None and len(key) != 32:
            raise ValueError("encryption key must be 32 bytes")
        self._aes = AESGCM(key) if key else None

    @property
    def available(self) -> bool:
        return self._aes is not None

    def encrypt(
        self, plaintext: str, organization_id: UUID, provider_name: str, purpose: str = "provider-key"
    ) -> EncryptedSecret:
        """`purpose` + organization + name are bound as associated data: a ciphertext cannot be moved to
        another organization, record or kind of secret."""
        if self._aes is None:
            raise SecretsUnavailable
        nonce = os.urandom(12)
        ct = self._aes.encrypt(nonce, plaintext.encode(), _aad(organization_id, provider_name, purpose))
        return EncryptedSecret(ct, nonce, hint_for(plaintext))

    def decrypt(
        self,
        ciphertext: bytes,
        nonce: bytes,
        organization_id: UUID,
        provider_name: str,
        purpose: str = "provider-key",
    ) -> str:
        if self._aes is None:
            raise SecretsUnavailable
        try:
            return self._aes.decrypt(
                nonce, ciphertext, _aad(organization_id, provider_name, purpose)
            ).decode()
        except InvalidTag as exc:
            raise SecretDecryptionError from exc
