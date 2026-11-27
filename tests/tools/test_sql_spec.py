import pytest
from rag_foundry_tools.sql import SqlToolError, compile_query, parse_spec, validate_spec
from sql_support import CATALOG, RIYADH, SCOPE_A, SCOPE_B


def spec(**over):
    base = {"view": "v_sales", "select": ["region"], "filters": [], "limit": 10}
    base.update(over)
    return parse_spec(base)


def code_of(data):
    with pytest.raises(SqlToolError) as err:
        validate_spec(parse_spec(data) if isinstance(data, dict) else data, CATALOG)
    return err.value.code


def sel(**over):
    base = {"view": "v_sales", "select": ["region"]}
    base.update(over)
    return base


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (sel(view="users"), "sql_unknown_object"),
        (sel(view="sqlite_master"), "sql_unknown_object"),
        (sel(select=["password_hash"]), "sql_unknown_object"),
        (sel(select=[{"agg": "group_concat", "column": "region"}]), "sql_function_denied"),
        (sel(filters=[{"column": "tenant_id", "op": "=", "value": "x"}]), "sql_scope_override"),
        (sel(select=["project_id"]), "sql_scope_override"),
        (sel(filters=[{"column": "amount", "op": "=", "value": "ten"}]), "sql_type_mismatch"),
        (sel(filters=[{"column": "region", "op": "=", "value": 5}]), "sql_type_mismatch"),
        (sel(filters=[{"column": "sold_on", "op": "=", "value": "not-a-date"}]), "sql_type_mismatch"),
        (sel(select=[{"agg": "sum", "column": "region"}]), "sql_type_mismatch"),
        (sel(filters=[{"column": "amount", "op": "prefix", "value": "1"}]), "sql_type_mismatch"),
        (sel(filters=[{"column": "amount", "op": "between", "value": [1]}]), "sql_spec_invalid"),
        (sel(select=["region", {"agg": "count", "column": "*"}]), "sql_spec_invalid"),
        (sel(order_by=[{"column": "amount"}]), "sql_unknown_object"),
    ],
)
def test_denials_exact_codes(data, code):
    assert code_of(data) == code


def test_structural_limits_are_spec_invalid():
    flt = {"column": "amount", "op": "=", "value": 1}
    for data in (
        sel(filters=[flt] * 9),
        sel(limit=0),
        sel(limit=201),
        sel(select=[]),
        sel(select=["region"] * 9),
        sel(group_by=["region"] * 4),
        sel(extra="x"),
        sel(filters=[{"column": "region", "op": "in", "value": [str(i) for i in range(33)]}]),
        sel(filters=[{"column": "region", "op": "=", "value": "x" * 501}]),
        sel(filters=[{"column": "region", "op": "in", "value": []}]),
    ):
        with pytest.raises(SqlToolError) as err:
            parse_spec(data)
        assert err.value.code == "sql_spec_invalid"


def test_boundary_limits_accepted():
    ok = sel(filters=[{"column": "region", "op": "in", "value": [str(i) for i in range(32)]}])
    validate_spec(parse_spec(ok), CATALOG)
    validate_spec(parse_spec(sel(filters=[{"column": "region", "op": "=", "value": "x" * 500}])), CATALOG)


def test_error_messages_are_code_only():
    with pytest.raises(SqlToolError) as err:
        parse_spec(sel(filters=[{"column": "region", "op": "=", "value": "SECRET" + "x" * 600}]))
    assert str(err.value) == "sql_spec_invalid"
    assert err.value.__cause__ is None


def test_model_view_hides_scope_and_base_tables():
    shown = str(CATALOG.model_view())
    assert "tenant_id" not in shown
    assert "project_id" not in shown
    assert "sales" not in shown.replace("v_sales", "")


@pytest.mark.parametrize("dialect", ["sqlite", "postgresql"])
def test_values_only_in_params_and_scope_always_present(dialect):
    secret = "Zq-LITERAL-9917"
    s = spec(
        select=["region"],
        filters=[
            {"column": "region", "op": "=", "value": secret},
            {"column": "region", "op": "in", "value": [secret + "1", secret + "2"]},
            {"column": "amount", "op": "between", "value": [123456, 654321]},
            {"column": "region", "op": "prefix", "value": secret + "p"},
        ],
    )
    c = compile_query(s, CATALOG, SCOPE_A, 200, dialect)
    for needle in (secret, "123456", "654321", SCOPE_A.tenant_id, SCOPE_A.project_id):
        assert needle not in c.sql
    assert "tenant_id" in c.sql
    assert "project_id" in c.sql
    assert SCOPE_A.tenant_id in c.params.values()
    assert secret in c.params.values()
    assert "POSTCOMPILE" not in c.sql
    assert c.sql.count("LIMIT") == 1


def test_named_param_styles():
    s = spec(filters=[{"column": "region", "op": "=", "value": "x"}])
    assert ":scope_tenant" in compile_query(s, CATALOG, SCOPE_A, 200, "sqlite").sql
    assert "%(scope_tenant)s" in compile_query(s, CATALOG, SCOPE_A, 200, "postgresql").sql


def test_deterministic_hashes_and_different_scope_same_sql():
    s = spec(filters=[{"column": "amount", "op": ">", "value": 3}])
    a = compile_query(s, CATALOG, SCOPE_A, 200)
    assert a.sql_sha256 == compile_query(s, CATALOG, SCOPE_A, 200).sql_sha256
    assert a.spec_sha256 == compile_query(s, CATALOG, SCOPE_B, 200).spec_sha256
    assert a.sql_sha256 == compile_query(s, CATALOG, SCOPE_B, 200).sql_sha256
    assert a.view_version == 3
    other = spec(filters=[{"column": "amount", "op": ">", "value": 4}])
    assert compile_query(other, CATALOG, SCOPE_A, 200).spec_sha256 != a.spec_sha256


def test_default_order_covers_all_selected_and_limit_is_capped():
    s = spec(select=["region", {"agg": "sum", "column": "amount"}], group_by=["region"], limit=200)
    c = compile_query(s, CATALOG, SCOPE_A, 7)
    assert "ORDER BY v_sales.region ASC, sum_amount ASC" in c.sql
    assert c.limit == 7
    assert 8 in c.params.values()


def test_prefix_escapes_wildcards_in_param():
    c = compile_query(spec(filters=[{"column": "note", "op": "prefix", "value": "100%_"}]), CATALOG, SCOPE_A, 200)
    assert "ESCAPE" in c.sql
    assert "100/%/_" in c.params.values()


def test_arabic_value_stays_in_params():
    c = compile_query(spec(filters=[{"column": "region", "op": "=", "value": RIYADH}]), CATALOG, SCOPE_A, 200)
    assert RIYADH not in c.sql
    assert RIYADH in c.params.values()


def test_direct_validation_error_does_not_echo_input():
    from pydantic import ValidationError
    from rag_foundry_tools.sql import QuerySpec

    canary = "CANARY-9917-" + "x" * 600
    with pytest.raises(ValidationError) as err:
        QuerySpec(view="v_sales", select=["region"], filters=[{"column": "region", "op": "=", "value": canary}])
    assert "CANARY-9917" not in str(err.value)
