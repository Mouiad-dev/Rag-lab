import sqlite3

from rag_foundry_domain.documents import Scope
from rag_foundry_tools.sql import SqlCatalog, ViewSpec

SCOPE_A = Scope(tenant_id="11111111-1111-4111-8111-111111111111", project_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
SCOPE_B = Scope(tenant_id="22222222-2222-4222-8222-222222222222", project_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
RIYADH = "\u0627\u0644\u0631\u064a\u0627\u0636"
CAIRO = "\u0627\u0644\u0642\u0627\u0647\u0631\u0629"

CATALOG = SqlCatalog(
    datasource_id="demo",
    aggregates=frozenset({"count", "sum", "avg", "min", "max"}),
    views=(
        ViewSpec(
            name="v_sales",
            version=3,
            description="Sales rows per region",
            columns={"region": "text", "amount": "int", "price": "real", "sold_on": "date", "note": "text"},
            tenant_column="tenant_id",
            project_column="project_id",
            base_tables=("sales",),
        ),
        ViewSpec(
            name="v_loop",
            version=1,
            description="Runaway recursive view",
            columns={"x": "int"},
            tenant_column="tenant_id",
            project_column="project_id",
            base_tables=(),
        ),
    ),
)


def _build(path):
    conn = sqlite3.connect(path)
    conn.executescript(
        f"""
        CREATE TABLE sales (id INTEGER PRIMARY KEY, tenant_id TEXT, project_id TEXT, region TEXT,
                            amount INTEGER, price REAL, sold_on TEXT, note TEXT);
        CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, password_hash TEXT);
        INSERT INTO users VALUES (1, 'root', 'HASH-CANARY');
        CREATE VIEW v_sales AS SELECT tenant_id, project_id, region, amount, price, sold_on, note FROM sales;
        CREATE VIEW v_loop AS
            WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c)
            SELECT x, '{SCOPE_A.tenant_id}' AS tenant_id, '{SCOPE_A.project_id}' AS project_id FROM c;
        """
    )
    rows = [
        (SCOPE_A, "north", 10, 1.5, "2024-01-05", "100% sure"),
        (SCOPE_A, "north", 20, 2.5, "2024-02-05", "plain"),
        (SCOPE_A, "south", 5, 0.5, "2024-03-05", "a_b"),
        (SCOPE_A, RIYADH, 7, 3.0, "2024-04-05", "axb"),
        (SCOPE_B, "north", 1000, 9.0, "2024-01-06", "B-SECRET"),
        (SCOPE_B, CAIRO, 2000, 8.0, "2024-01-07", "B-SECRET"),
    ]
    for scope, region, amount, price, day, note in rows:
        conn.execute(
            "INSERT INTO sales (tenant_id, project_id, region, amount, price, sold_on, note) VALUES (?,?,?,?,?,?,?)",
            (scope.tenant_id, scope.project_id, region, amount, price, day, note),
        )
    conn.commit()
    conn.close()
