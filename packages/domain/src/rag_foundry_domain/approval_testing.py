"""In-memory approval request repository and the shared contract checks the SQL repository reuses."""

from __future__ import annotations

import dataclasses
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from rag_foundry_domain.approvals import (
    EFFECTIVE_STATUSES,
    LIST_LIMIT_MAX,
    ApprovalRequest,
    ApprovalRequestRepository,
)
from rag_foundry_domain.documents import Scope, new_id
from rag_foundry_domain.errors import ApprovalError, NotFoundError
from rag_foundry_domain.run_events import require_utc
from rag_foundry_domain.testing import make_scope

HASH_A = "a" * 64
HASH_B = "b" * 64


class InMemoryApprovalRequestRepository:
    def __init__(self) -> None:
        self._rows: dict[str, ApprovalRequest] = {}

    def _find(self, scope: Scope, approval_id: str) -> ApprovalRequest:
        row = self._rows.get(approval_id) if isinstance(approval_id, str) else None
        if row is None or row.scope != scope:
            raise NotFoundError()
        return row

    async def create(self, request: ApprovalRequest) -> ApprovalRequest:
        if request.status != "pending" or request.decided_by is not None or request.decided_at is not None:
            raise ValueError("new approval request must be pending")
        if request.id in self._rows:
            raise ValueError("duplicate approval id")
        self._rows[request.id] = request
        return request

    async def get(self, scope: Scope, approval_id: str) -> ApprovalRequest:
        return self._find(scope, approval_id)

    async def list(
        self, scope: Scope, *, status: str | None = None, now: datetime, limit: int = 50
    ) -> list[ApprovalRequest]:
        require_utc(now)
        if type(limit) is not int or not 1 <= limit <= LIST_LIMIT_MAX:
            raise ValueError("invalid page")
        if status is not None and status not in EFFECTIVE_STATUSES:
            raise ValueError("invalid approval status")
        rows = [
            row
            for row in self._rows.values()
            if row.scope == scope and (status is None or row.effective_status(now) == status)
        ]
        rows.sort(key=lambda row: (row.requested_at, row.id), reverse=True)
        return rows[:limit]

    async def find_latest(
        self, scope: Scope, *, source_id: str, tool: str, args_sha256: str, call_actor: str
    ) -> ApprovalRequest | None:
        binding = (source_id, tool, args_sha256, call_actor)
        rows = [
            row
            for row in self._rows.values()
            if row.scope == scope and (row.source_id, row.tool, row.args_sha256, row.call_actor) == binding
        ]
        return max(rows, key=lambda row: (row.requested_at, row.id), default=None)

    async def decide(
        self,
        scope: Scope,
        approval_id: str,
        *,
        approve: bool,
        args_sha256: str,
        actor: str,
        now: datetime,
        allow_self_decision: bool = False,
    ) -> ApprovalRequest:
        require_utc(now)
        row = self._find(scope, approval_id)
        if row.status != "pending":
            raise ApprovalError("approval_not_pending")
        if actor == row.call_actor and not allow_self_decision:
            raise ApprovalError("approval_self_decision")
        if now >= row.expires_at:
            raise ApprovalError("approval_expired")  # no write: the stored row stays pending
        if args_sha256 != row.args_sha256:
            raise ApprovalError("approval_args_changed")
        updated = dataclasses.replace(
            row, status="approved" if approve else "rejected", decided_by=actor, decided_at=now
        )
        self._rows[approval_id] = updated
        return updated


class ApprovalRepoFactory(Protocol):
    def __call__(self) -> Awaitable[ApprovalRequestRepository]: ...


NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
NAIVE = datetime(2026, 1, 1, 12, 0)


def make_request(
    scope: Scope,
    *,
    tool: str = "send_mail",
    args_sha256: str = HASH_A,
    call_actor: str = "alice",
    source_id: str = "src",
    requested_at: datetime = NOW,
    ttl: timedelta = timedelta(hours=1),
    run_id: str | None = None,
) -> ApprovalRequest:
    return ApprovalRequest(
        id=new_id(),
        scope=scope,
        source_id=source_id,
        tool=tool,
        args_json='{"to":"x"}',
        args_sha256=args_sha256,
        call_actor=call_actor,
        run_id=run_id,
        requested_at=requested_at,
        expires_at=requested_at + ttl,
    )


async def _raises(awaitable: Awaitable[object], expected: type[Exception]) -> Exception:
    try:
        await awaitable
    except expected as error:
        return error
    raise AssertionError(f"{expected.__name__} not raised")


async def _code(awaitable: Awaitable[object]) -> str:
    error = await _raises(awaitable, ApprovalError)
    return error.code  # type: ignore[attr-defined]


async def check_approval_scope_isolation(factory: ApprovalRepoFactory) -> None:
    repo = await factory()
    owner = make_scope()
    other_project = Scope(tenant_id=owner.tenant_id, project_id=make_scope().project_id)
    other_tenant = make_scope()
    created = await repo.create(make_request(owner))
    unknown = await _raises(repo.get(owner, new_id()), NotFoundError)
    for foreign in (other_project, other_tenant):
        error = await _raises(repo.get(foreign, created.id), NotFoundError)
        assert str(error) == str(unknown)
        await _raises(
            repo.decide(foreign, created.id, approve=True, args_sha256=HASH_A, actor="bob", now=NOW), NotFoundError
        )
        assert await repo.list(foreign, now=NOW) == []
        found = await repo.find_latest(
            foreign, source_id="src", tool="send_mail", args_sha256=HASH_A, call_actor="alice"
        )
        assert found is None
    assert (await repo.get(owner, created.id)).status == "pending"


async def check_approval_decisions(factory: ApprovalRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    first = await repo.create(make_request(scope))
    approved = await repo.decide(scope, first.id, approve=True, args_sha256=HASH_A, actor="bob", now=NOW)
    assert (approved.status, approved.decided_by, approved.decided_at) == ("approved", "bob", NOW)
    assert approved.decision_valid(NOW) and not approved.decision_valid(approved.expires_at)
    assert await repo.get(scope, first.id) == approved
    for approve in (True, False):
        code = await _code(repo.decide(scope, first.id, approve=approve, args_sha256=HASH_A, actor="eve", now=NOW))
        assert code == "approval_not_pending"
    second = await repo.create(make_request(scope))
    rejected = await repo.decide(scope, second.id, approve=False, args_sha256=HASH_A, actor="bob", now=NOW)
    assert rejected.status == "rejected" and not rejected.decision_valid(NOW)


async def check_approval_expiry_and_hash(factory: ApprovalRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    request = await repo.create(make_request(scope))
    late = request.expires_at
    code = await _code(repo.decide(scope, request.id, approve=True, args_sha256=HASH_A, actor="bob", now=late))
    assert code == "approval_expired"
    stored = await repo.get(scope, request.id)
    assert (stored.status, stored.decided_by, stored.decided_at) == ("pending", None, None)
    assert stored.effective_status(late) == "expired" and stored.effective_status(NOW) == "pending"
    assert [r.id for r in await repo.list(scope, status="expired", now=late)] == [request.id]
    assert await repo.list(scope, status="pending", now=late) == []
    assert [r.id for r in await repo.list(scope, status="pending", now=NOW)] == [request.id]
    fresh = await repo.create(make_request(scope))
    code = await _code(repo.decide(scope, fresh.id, approve=True, args_sha256=HASH_B, actor="bob", now=NOW))
    assert code == "approval_args_changed"
    assert (await repo.get(scope, fresh.id)).status == "pending"
    # an expired request decided with a wrong hash still reports expiry first
    code = await _code(repo.decide(scope, request.id, approve=True, args_sha256=HASH_B, actor="bob", now=late))
    assert code == "approval_expired"
    await _raises(repo.decide(scope, fresh.id, approve=True, args_sha256=HASH_A, actor="bob", now=NAIVE), ValueError)
    await _raises(repo.list(scope, now=NAIVE), ValueError)
    assert (await repo.get(scope, fresh.id)).status == "pending"
    # decide order: not_pending beats expired; unknown scope beats everything
    ok = await repo.create(make_request(scope))
    no = await repo.create(make_request(scope))
    await repo.decide(scope, ok.id, approve=True, args_sha256=HASH_A, actor="bob", now=NOW)
    await repo.decide(scope, no.id, approve=False, args_sha256=HASH_A, actor="bob", now=NOW)
    for row in (ok, no):
        for approve in (True, False):
            code = await _code(repo.decide(scope, row.id, approve=approve, args_sha256=HASH_A, actor="eve", now=late))
            assert code == "approval_not_pending"
    foreign = make_scope()
    for row in (request, ok):
        await _raises(
            repo.decide(foreign, row.id, approve=True, args_sha256=HASH_A, actor="eve", now=late), NotFoundError
        )
    # status filters after expiry: decided rows keep their stored status
    approved_row = await repo.get(scope, ok.id)
    rejected_row = await repo.get(scope, no.id)
    assert (approved_row.status, rejected_row.status) == ("approved", "rejected")
    after = approved_row.expires_at
    assert [r.id for r in await repo.list(scope, status="approved", now=after)] == [ok.id]
    assert [r.id for r in await repo.list(scope, status="rejected", now=after)] == [no.id]
    expired_ids = {r.id for r in await repo.list(scope, status="expired", now=after)}
    assert ok.id not in expired_ids and no.id not in expired_ids and request.id in expired_ids


async def check_approval_ties(factory: ApprovalRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    pair = [await repo.create(make_request(scope, requested_at=NOW)) for _ in range(4)]
    expected = [r.id for r in sorted(pair, key=lambda r: r.id, reverse=True)]
    assert [r.id for r in await repo.list(scope, now=NOW)] == expected
    found = await repo.find_latest(scope, source_id="src", tool="send_mail", args_sha256=HASH_A, call_actor="alice")
    assert found is not None and found.id == expected[0]


async def check_approval_list_and_find_latest(factory: ApprovalRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    rows = [
        await repo.create(make_request(scope, requested_at=NOW + timedelta(minutes=i), args_sha256=HASH_A))
        for i in range(3)
    ]
    other_args = await repo.create(make_request(scope, requested_at=NOW + timedelta(minutes=9), args_sha256=HASH_B))
    other_actor = await repo.create(make_request(scope, requested_at=NOW + timedelta(minutes=8), call_actor="carol"))
    other_tool = await repo.create(make_request(scope, requested_at=NOW + timedelta(minutes=7), tool="other"))
    listed = await repo.list(scope, now=NOW)
    assert [r.id for r in listed] == [r.id for r in (other_args, other_actor, other_tool, rows[2], rows[1], rows[0])]
    assert len(await repo.list(scope, now=NOW, limit=2)) == 2
    for limit in (0, 101):
        await _raises(repo.list(scope, now=NOW, limit=limit), ValueError)
    await _raises(repo.list(scope, status="bogus", now=NOW), ValueError)
    found = await repo.find_latest(scope, source_id="src", tool="send_mail", args_sha256=HASH_A, call_actor="alice")
    assert found is not None and found.id == rows[2].id
    none_args = await repo.find_latest(
        scope, source_id="src", tool="send_mail", args_sha256="c" * 64, call_actor="alice"
    )
    none_source = await repo.find_latest(
        scope, source_id="nope", tool="send_mail", args_sha256=HASH_A, call_actor="alice"
    )
    assert none_args is None and none_source is None


async def check_approval_requester_not_approver(factory: ApprovalRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    row = await repo.create(make_request(scope, call_actor="alice"))
    for approve in (True, False):
        code = await _code(repo.decide(scope, row.id, approve=approve, args_sha256=HASH_A, actor="alice", now=NOW))
        assert code == "approval_self_decision"
    stored = await repo.get(scope, row.id)
    assert (stored.status, stored.decided_by, stored.decided_at) == ("pending", None, None)
    allowed = await repo.decide(
        scope, row.id, approve=True, args_sha256=HASH_A, actor="alice", now=NOW, allow_self_decision=True
    )
    assert (allowed.status, allowed.decided_by) == ("approved", "alice")
    other = await repo.create(make_request(scope, call_actor="alice"))
    for flag in (False, True):
        fresh = await repo.create(make_request(scope, call_actor="alice"))
        done = await repo.decide(
            scope, fresh.id, approve=False, args_sha256=HASH_A, actor="bob", now=NOW, allow_self_decision=flag
        )
        assert (done.status, done.decided_by) == ("rejected", "bob")
    assert (await repo.get(scope, other.id)).status == "pending"


APPROVAL_REPOSITORY_CHECKS = (
    check_approval_requester_not_approver,
    check_approval_scope_isolation,
    check_approval_decisions,
    check_approval_expiry_and_hash,
    check_approval_list_and_find_latest,
    check_approval_ties,
)
