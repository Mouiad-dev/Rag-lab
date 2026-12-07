"""Content-free errors for the shared tool source layer."""

CODES = frozenset(
    {
        "tool_not_allowed",
        "tool_args_invalid",
        "tool_schema_changed",
        "tool_scope_mismatch",
        "tool_timeout",
        "tool_failed",
        "tool_result_too_large",
        "approval_required",
        "approval_invalid",
        "approval_pending",
        "approval_denied",
        "approval_expired",
        "approval_not_configured",
        "actor_required",
    }
)


class ToolError(Exception):
    """A stable tool error code without arguments or result content."""

    def __init__(self, code: str, *, approval_id: str | None = None) -> None:
        if code not in CODES:
            raise ValueError("unknown tool error code")
        super().__init__(code)
        self.code = code
        # Opaque approval request ID only; never arguments or results.
        self.approval_id = approval_id
