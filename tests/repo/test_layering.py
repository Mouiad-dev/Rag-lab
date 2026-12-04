"""Enforce package import boundaries using AST only (never import project modules)."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    result = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            result.add(node.module)
    return result


def test_api_storage_import_is_confined_to_container():
    root = ROOT / "apps/api/src/rag_foundry_api"
    for path in root.rglob("*.py"):
        imports = _imports(path)
        if any(name == "rag_foundry_storage" or name.startswith("rag_foundry_storage.") for name in imports):
            assert path.name == "container.py", path


def test_api_does_not_import_sqlalchemy():
    root = ROOT / "apps/api/src/rag_foundry_api"
    for path in root.rglob("*.py"):
        assert not any(name == "sqlalchemy" or name.startswith("sqlalchemy.") for name in _imports(path)), path


# ADR-0026 (owner decision D3, 2026-11-28) narrows ADR-0015 D3: the constrained SQL tool may use SQLAlchemy Core
# to build and compile queries (expressions and dialects only). Engines, connections, sessions, the ORM, pools and
# asyncio extensions stay confined to the storage package.
_SQL_TOOL_DIR = ROOT / "packages/tools/src/rag_foundry_tools/sql"
_CORE_MODULES = ("sqlalchemy", "sqlalchemy.sql", "sqlalchemy.dialects")
_ENGINE_NAMES = {
    "create_engine",
    "engine_from_config",
    "create_mock_engine",
    "create_pool_from_url",
    "Engine",
    "Connection",
    "MetaData",
    "Table",
    "text",
    "event",
    "inspect",
    "orm",
    "engine",
    "ext",
    "pool",
}


def _sqlalchemy_names(path: Path) -> set[tuple[str, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    result = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update((alias.name, "") for alias in node.names if alias.name.split(".")[0] == "sqlalchemy")
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "sqlalchemy":
            result.update((node.module, alias.name) for alias in node.names)
    return result


def _is_core_import(module: str, name: str) -> bool:
    in_core = module == "sqlalchemy" or any(module == m or module.startswith(m + ".") for m in _CORE_MODULES[1:])
    if not in_core:
        return False
    return name not in _ENGINE_NAMES and not module.startswith(("sqlalchemy.engine", "sqlalchemy.orm"))


def test_only_storage_package_imports_sqlalchemy_or_storage():
    for path in (ROOT / "packages").glob("*/src/**/*.py"):
        package = path.parts[path.parts.index("packages") + 1]
        if package == "storage":
            continue
        for name in _imports(path):
            assert not (name == "rag_foundry_storage" or name.startswith("rag_foundry_storage.")), path
            if path.is_relative_to(_SQL_TOOL_DIR):
                continue
            assert not (name == "sqlalchemy" or name.startswith("sqlalchemy.")), path
        if path.is_relative_to(_SQL_TOOL_DIR):
            for module, imported in _sqlalchemy_names(path):
                assert module != "sqlalchemy" or imported, path  # bare `import sqlalchemy` would expose engines
                assert _is_core_import(module, imported), (path, module, imported)


def test_sql_tool_core_rule_rejects_engine_imports():
    assert _is_core_import("sqlalchemy", "select")
    assert _is_core_import("sqlalchemy.dialects", "sqlite")
    assert _is_core_import("sqlalchemy.dialects.postgresql", "psycopg")
    assert not _is_core_import("sqlalchemy", "create_engine")
    assert not _is_core_import("sqlalchemy", "text")
    assert not _is_core_import("sqlalchemy.orm", "Session")
    assert not _is_core_import("sqlalchemy.ext.asyncio", "create_async_engine")
    assert not _is_core_import("sqlalchemy.engine", "Engine")


# ADR-0026 D5: the MCP SDK is an optional extra and is imported only by the MCP client tool source.
_MCP_DIR = ROOT / "packages/tools/src/rag_foundry_tools/mcp"


def test_mcp_sdk_import_is_confined_to_mcp_tool_source():
    for path in (ROOT / "packages").glob("*/src/**/*.py"):
        if path.is_relative_to(_MCP_DIR):
            continue
        for name in _imports(path):
            assert not (name == "mcp" or name.startswith("mcp.")), path
    for path in (ROOT / "apps").glob("*/src/**/*.py"):
        for name in _imports(path):
            assert not (name == "mcp" or name.startswith("mcp.")), path


# ADR-0026 D6: LangChain core types and the optional langgraph-supervisor package are imported only by the R36
# adapter module and the R36 workflow.
_R36_MODULES = {
    ROOT / "packages/answering/src/rag_foundry_answering/chat_port_model.py",
    ROOT / "packages/answering/src/rag_foundry_answering/multi_agent.py",
}
_R36_ROOTS = ("langchain_core", "langgraph_supervisor")


def _imports_r36_roots(path: Path) -> bool:
    return any(name.split(".")[0] in _R36_ROOTS for name in _imports(path))


def test_langchain_core_and_supervisor_imports_are_confined_to_r36_modules():
    for path in [*(ROOT / "packages").glob("*/src/**/*.py"), *(ROOT / "apps").glob("*/src/**/*.py")]:
        if path in _R36_MODULES:
            continue
        assert not _imports_r36_roots(path), path
    for path in _R36_MODULES:
        assert _imports_r36_roots(path), path  # the allow-list names real importers
