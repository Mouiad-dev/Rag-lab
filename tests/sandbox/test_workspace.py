import asyncio
import os
import stat
import sys

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import RunWorkspace, SandboxError, SandboxSpec

SCOPE_A = Scope(tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
SCOPE_B = Scope(tenant_id="11111111-2222-4333-8444-555555555555", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")


def run(coro):
    return asyncio.run(coro)


def make(tmp_path, **spec):
    ws = RunWorkspace(tmp_path / "root")
    handle = run(ws.create("run-1", SCOPE_A, SandboxSpec(**spec)))
    return ws, handle


def try_symlink(link, target):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("OS refused symlink creation (no privilege)")


BAD_NAMES = [
    "../x",
    "a/b",
    "a\\b",
    "C:x",
    "\\\\srv\\s",
    "/etc/passwd",
    "NUL",
    "con.txt",
    "x.",
    "a\x00b",
    "a" * 65,
    "",
]


@pytest.mark.parametrize("name", BAD_NAMES)
def test_bad_names_rejected(tmp_path, name):
    ws, h = make(tmp_path)
    with pytest.raises(SandboxError) as ei:
        run(ws.stage(h, name, b"x"))
    assert ei.value.code in {"invalid_name", "path_escape"}
    assert str(tmp_path) not in str(ei.value)


def test_stage_ok_and_duplicate_refused(tmp_path):
    ws, h = make(tmp_path)
    info = run(ws.stage(h, "a.txt", b"hello"))
    assert info.size == 5 and len(info.sha256) == 64
    with pytest.raises(SandboxError) as ei:
        run(ws.stage(h, "a.txt", b"again"))
    assert ei.value.code == "invalid_name"


def test_stage_size_caps(tmp_path):
    ws, h = make(tmp_path, max_stage_bytes=4, max_stage_total_bytes=6)
    run(ws.stage(h, "a", b"abcd"))
    with pytest.raises(SandboxError) as ei:
        run(ws.stage(h, "b", b"abcde"))
    assert ei.value.code == "size_limit"
    with pytest.raises(SandboxError) as ei:
        run(ws.stage(h, "c", b"abc"))
    assert ei.value.code == "size_limit"


def test_cross_run_isolation_and_scope(tmp_path):
    ws = RunWorkspace(tmp_path / "root")
    spec = SandboxSpec(declared_outputs=("o.txt",))
    a = run(ws.create("run-a", SCOPE_A, spec))
    b = run(ws.create("run-b", SCOPE_A, spec))
    run(ws.stage(a, "same.txt", b"A-bytes"))
    run(ws.stage(b, "same.txt", b"B-bytes"))
    (ws.root / a.sandbox_id / "out" / "o.txt").write_bytes(b"A-out")
    (ws.root / b.sandbox_id / "out" / "o.txt").write_bytes(b"B-out")
    assert run(ws.collect(b))[0].data == b"B-out"
    assert (ws.root / b.sandbox_id / "in" / "same.txt").read_bytes() == b"B-bytes"
    wrong_scope = a.model_copy(update={"scope": SCOPE_B})
    wrong_run = a.model_copy(update={"run_id": "run-b"})
    for bad in (wrong_scope, wrong_run):
        for call in (lambda h: ws.collect(h), lambda h: ws.stage(h, "n.txt", b"x"), lambda h: ws.destroy(h)):
            with pytest.raises(SandboxError) as ei:
                run(call(bad))
            assert ei.value.code == "scope_mismatch"
    assert (ws.root / a.sandbox_id).exists()


def test_symlink_outputs_refused(tmp_path):
    ws = RunWorkspace(tmp_path / "root")
    spec = SandboxSpec(declared_outputs=("o1.txt", "o2.txt"))
    a = run(ws.create("run-a", SCOPE_A, spec))
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"secret")
    run(ws.stage(a, "in.txt", b"in-data"))
    out = ws.root / a.sandbox_id / "out"
    try_symlink(out / "o1.txt", outside)
    with pytest.raises(SandboxError) as ei:
        run(ws.collect(a))
    assert ei.value.code == "symlink_refused"
    (out / "o1.txt").unlink()
    try_symlink(out / "o2.txt", ws.root / a.sandbox_id / "in" / "in.txt")
    with pytest.raises(SandboxError) as ei:
        run(ws.collect(a))
    assert ei.value.code == "symlink_refused"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX hardlink link-count check")
def test_hardlink_refused(tmp_path):
    ws = RunWorkspace(tmp_path / "root")
    a = run(ws.create("run-a", SCOPE_A, SandboxSpec(declared_outputs=("o.txt",))))
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"secret")
    os.link(outside, ws.root / a.sandbox_id / "out" / "o.txt")
    with pytest.raises(SandboxError) as ei:
        run(ws.collect(a))
    assert ei.value.code == "not_regular_file"


def test_directory_output_refused_and_size_cap(tmp_path):
    ws = RunWorkspace(tmp_path / "root")
    a = run(ws.create("r", SCOPE_A, SandboxSpec(declared_outputs=("d", "big"), max_output_bytes=4)))
    out = ws.root / a.sandbox_id / "out"
    (out / "d").mkdir()
    with pytest.raises(SandboxError) as ei:
        run(ws.collect(a))
    assert ei.value.code == "not_regular_file"
    (out / "d").rmdir()
    (out / "big").write_bytes(b"12345")
    with pytest.raises(SandboxError) as ei:
        run(ws.collect(a))
    assert ei.value.code == "size_limit"


def test_only_declared_outputs_and_undeclared_counted(tmp_path):
    ws = RunWorkspace(tmp_path / "root")
    a = run(ws.create("r", SCOPE_A, SandboxSpec(declared_outputs=("ok.txt", "missing.txt"))))
    out = ws.root / a.sandbox_id / "out"
    (out / "ok.txt").write_bytes(b"yes")
    (out / "extra1.txt").write_bytes(b"no")
    (out / "extra2.txt").write_bytes(b"no")
    got = run(ws.collect(a))
    assert [o.name for o in got] == ["ok.txt"] and got[0].data == b"yes"
    report = run(ws.destroy(a))
    assert report.removed and report.dropped_undeclared == 2


def test_destroy_does_not_chmod_symlink_target(tmp_path):
    ws, h = make(tmp_path)
    outside = tmp_path / "ro.txt"
    outside.write_bytes(b"x")
    os.chmod(outside, stat.S_IREAD)
    before = stat.S_IMODE(os.stat(outside).st_mode)
    try_symlink(ws.root / h.sandbox_id / "out" / "link", outside)
    ro = ws.root / h.sandbox_id / "out" / "ro.bin"
    ro.write_bytes(b"x")
    os.chmod(ro, stat.S_IREAD)
    run(ws.destroy(h))
    assert not (ws.root / h.sandbox_id).exists()
    assert stat.S_IMODE(os.stat(outside).st_mode) == before
    assert outside.read_bytes() == b"x"
    os.chmod(outside, stat.S_IWRITE | stat.S_IREAD)


def test_cleanup_readonly_idempotent_and_gone(tmp_path):
    ws, h = make(tmp_path)
    run(ws.stage(h, "a.txt", b"x"))
    p = ws.root / h.sandbox_id / "in" / "a.txt"
    os.chmod(p, stat.S_IREAD)
    assert run(ws.destroy(h)).removed
    assert not (ws.root / h.sandbox_id).exists()
    assert run(ws.destroy(h)).removed is False
    for call in (ws.stage(h, "b.txt", b"x"), ws.collect(h), ws.execute(h, None)):
        with pytest.raises(SandboxError) as ei:
            run(call)
        assert ei.value.code == "sandbox_gone"


def test_unknown_error_code_rejected():
    with pytest.raises(ValueError):
        SandboxError("nope")


def test_rmtree_handler_never_chmods_symlink_target(tmp_path):
    ws, h = make(tmp_path)
    outside = tmp_path / "ro.txt"
    outside.write_bytes(b"x")
    os.chmod(outside, stat.S_IREAD)
    before = stat.S_IMODE(os.stat(outside).st_mode)
    link = ws.root / h.sandbox_id / "out" / "link"
    try_symlink(link, outside)
    RunWorkspace._on_rmtree_error(ws.root / h.sandbox_id, os.unlink, str(link), PermissionError())
    assert stat.S_IMODE(os.stat(outside).st_mode) == before
    os.chmod(outside, stat.S_IWRITE | stat.S_IREAD)


def test_rmtree_handler_ignores_paths_outside_run_dir(tmp_path):
    ws, h = make(tmp_path)
    outside = tmp_path / "ro.txt"
    outside.write_bytes(b"x")
    os.chmod(outside, stat.S_IREAD)
    before = stat.S_IMODE(os.stat(outside).st_mode)
    RunWorkspace._on_rmtree_error(ws.root / h.sandbox_id, os.unlink, str(outside), PermissionError())
    assert stat.S_IMODE(os.stat(outside).st_mode) == before
    assert outside.exists()
    os.chmod(outside, stat.S_IWRITE | stat.S_IREAD)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory mode 000 behaviour")
def test_destroy_with_unreadable_subdir(tmp_path):
    ws, h = make(tmp_path)
    sub = ws.root / h.sandbox_id / "out" / "sub"
    sub.mkdir()
    (sub / "f").write_bytes(b"x")
    os.chmod(sub, 0)
    try:
        try:
            run(ws.destroy(h))
        except SandboxError as exc:
            assert exc.code == "destroy_failed"
        else:
            assert not (ws.root / h.sandbox_id).exists()
    finally:
        if sub.exists():
            os.chmod(sub, 0o700)


def test_duplicate_declared_outputs_rejected():
    with pytest.raises(ValueError):
        SandboxSpec(declared_outputs=("a", "a"))
