"""Content-free sandbox errors: a code only, never a path or file content."""

CODES = frozenset(
    {
        "invalid_name",
        "path_escape",
        "symlink_refused",
        "not_regular_file",
        "output_unreadable",
        "size_limit",
        "undeclared_output",
        "scope_mismatch",
        "sandbox_gone",
        "destroy_failed",
        "reap_failed",
        "create_failed",
        "secret_in_env",
        "secret_in_output",
        "isolation_insufficient",
        "backend_unavailable",
    }
)


class SandboxError(Exception):
    """Raised with a stable code. The message is the code itself."""

    def __init__(self, code: str) -> None:
        if code not in CODES:
            raise ValueError("unknown sandbox error code")
        super().__init__(code)
        self.code = code
