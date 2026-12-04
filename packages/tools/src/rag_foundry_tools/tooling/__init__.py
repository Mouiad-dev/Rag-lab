"""Framework-neutral guarded tool interfaces."""

from rag_foundry_tools.tooling.approval import ApprovalDecision, ApprovalStore, InMemoryApprovalStore, check
from rag_foundry_tools.tooling.approval_gate import ApprovingToolSource, approving
from rag_foundry_tools.tooling.canonical import args_sha256, canonical_args, schema_sha256
from rag_foundry_tools.tooling.errors import ToolError
from rag_foundry_tools.tooling.guard import guard_call
from rag_foundry_tools.tooling.local import FunctionToolSource
from rag_foundry_tools.tooling.ports import ToolSource
from rag_foundry_tools.tooling.result import ToolResult
from rag_foundry_tools.tooling.spec import ToolDescriptor

__all__ = [
    "ApprovalDecision",
    "ApprovalStore",
    "ApprovingToolSource",
    "FunctionToolSource",
    "InMemoryApprovalStore",
    "ToolDescriptor",
    "ToolError",
    "ToolResult",
    "ToolSource",
    "approving",
    "args_sha256",
    "canonical_args",
    "check",
    "guard_call",
    "schema_sha256",
]
