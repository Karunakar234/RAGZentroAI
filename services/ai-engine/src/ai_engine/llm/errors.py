"""Provider error taxonomy.

`retryable` decides whether the router may try the next fallback model. Errors caused by the
request itself (invalid input) are not retryable: another provider would reject it too.
Messages are written for API clients and must never contain secrets, URLs or upstream bodies.
"""


class ProviderError(Exception):
    code = "provider_error"
    retryable = True

    def __init__(self, message: str = "The model provider returned an error.") -> None:
        super().__init__(message)
        self.message = message


class ProviderUnavailable(ProviderError):
    code = "provider_unavailable"

    def __init__(self, message: str = "The model provider could not be reached.") -> None:
        super().__init__(message)


class ProviderTimeout(ProviderError):
    code = "provider_timeout"

    def __init__(self, message: str = "The model provider timed out.") -> None:
        super().__init__(message)


class ProviderAuthError(ProviderError):
    code = "provider_auth_failed"

    def __init__(self, message: str = "The provider rejected its credentials. Check the API key.") -> None:
        super().__init__(message)


class ProviderRateLimited(ProviderError):
    code = "provider_rate_limited"

    def __init__(self, message: str = "The provider rate limit was reached.") -> None:
        super().__init__(message)


class ModelNotFound(ProviderError):
    code = "model_not_found"

    def __init__(self, message: str = "The requested model is not available.") -> None:
        super().__init__(message)


class InvalidProviderRequest(ProviderError):
    code = "invalid_request"
    retryable = False

    def __init__(self, message: str = "The provider rejected the request as invalid.") -> None:
        super().__init__(message)


class UnknownProvider(ProviderError):
    code = "unknown_provider"

    def __init__(self, provider: str) -> None:
        super().__init__(f"No provider named '{provider}' is configured.")


def from_status(status: int) -> ProviderError:
    """Map an upstream HTTP status to a safe, typed error (the upstream body is never exposed)."""
    if status in (401, 403):
        return ProviderAuthError()
    if status == 404:
        return ModelNotFound()
    if status == 429:
        return ProviderRateLimited()
    if status in (400, 413, 422):
        return InvalidProviderRequest()
    return ProviderError(f"The model provider returned HTTP {status}.")


class RerankUnsupported(ProviderError):
    code = "rerank_unsupported"
    retryable = False

    def __init__(self, message: str = "This provider does not offer a rerank endpoint.") -> None:
        super().__init__(message)
