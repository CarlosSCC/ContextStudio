class ContextStudioError(Exception):
    """Base domain exception for ContextStudio."""

    code: str = "INTERNAL_ERROR"

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code


class ResourceNotFoundError(ContextStudioError):
    """Raised when a requested file or collection does not exist for the tenant."""

    code = "NOT_FOUND"


class DuplicateFileError(ContextStudioError):
    """Raised when an identical file hash already exists in the target collection."""

    code = "DUPLICATE_FILE"


class DimensionMismatchError(ContextStudioError):
    """Raised when active embedder dimensions differ from an existing vector collection."""

    code = "DIMENSION_MISMATCH"


class PayloadTooLargeError(ContextStudioError):
    """Raised when an uploaded file exceeds the configured maximum size."""

    code = "PAYLOAD_TOO_LARGE"


class UnsupportedMediaTypeError(ContextStudioError):
    """Raised when an uploaded file extension or MIME type is not supported."""

    code = "UNSUPPORTED_MEDIA_TYPE"


class AuthenticationError(ContextStudioError):
    """Raised when credentials, session cookies, or API keys are invalid."""

    code = "UNAUTHORIZED"


class AuthorizationError(ContextStudioError):
    """Raised when an authenticated user lacks permissions for an action."""

    code = "FORBIDDEN"
