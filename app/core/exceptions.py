"""Domain exception hierarchy mapped to HTTP responses."""


class LedgerFlowError(Exception):
    """Base exception for domain errors."""

    status_code: int = 400
    default_message: str = "Request could not be completed"

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class AuthenticationError(LedgerFlowError):
    status_code = 401
    default_message = "Authentication failed"


class ForbiddenError(LedgerFlowError):
    status_code = 403
    default_message = "Insufficient permissions"


class NotFoundError(LedgerFlowError):
    status_code = 404
    default_message = "Resource not found"


class ConflictError(LedgerFlowError):
    status_code = 409
    default_message = "Resource state conflict"


class InsufficientFundsError(ConflictError):
    default_message = "Insufficient wallet balance"


class BadRequestError(LedgerFlowError):
    status_code = 400
    default_message = "Invalid request"
