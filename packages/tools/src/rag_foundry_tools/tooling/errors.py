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
    }
)


class ToolError(Exception):
    """A stable tool error code without arguments or result content."""

    def __init__(self, code: str) -> None:
        if code not in CODES:
            raise ValueError("unknown tool error code")
        super().__init__(code)
        self.code = code
