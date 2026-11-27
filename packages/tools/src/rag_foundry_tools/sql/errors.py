"""Content-free SQL tool errors: a code only, never SQL text, values or paths."""

CODES = frozenset(
    {
        "sql_unknown_object",
        "sql_function_denied",
        "sql_scope_override",
        "sql_type_mismatch",
        "sql_spec_invalid",
        "sql_timeout",
        "sql_denied",
        "sql_unavailable",
    }
)


class SqlToolError(Exception):
    """Raised with a stable code. The message is the code itself."""

    def __init__(self, code: str) -> None:
        if code not in CODES:
            raise ValueError("unknown sql error code")
        super().__init__(code)
        self.code = code
