"""The Proposals API with fakes on app.state — owner-only list/get/decide/enact."""

import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.proposals import EnactmentPlan, NodeRow, ProposalRow, ProposalSummary
from jbrain.auth import service
from jbrain.config import Settings
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo


class FakeProposals:
    def __init__(self) -> None:
        self.plan = EnactmentPlan(enactable=("n1",), held=())
        self.decided: list[tuple[str, bool, str | None]] = []
        self.edited: list[tuple[str, str]] = []
        self.enacted: list[str] = []
        self.listed_session: str | None = None
        self._summary = ProposalSummary("p1", "correction", "staged", "health", "PCP is Dr. Lin", 1)
        self._proposal = ProposalRow("p1", "correction", "staged", "health", "PCP is Dr. Lin", None)
        self._nodes = [
            NodeRow(
                "n1",
                None,
                "leaf",
                "add_note",
                "PCP is Dr. Lin",
                {"body": "PCP is Dr. Lin"},
                (),
                "pending",
            )
        ]

    async def list_open(self, ctx: object, session_id: str | None = None) -> list[ProposalSummary]:
        self.listed_session = session_id
        return [self._summary]

    async def load(self, ctx: object, proposal_id: str):  # type: ignore[no-untyped-def]
        if proposal_id != "p1":
            raise ValueError("no proposal with that id in scope")
        return self._proposal, self._nodes

    async def decide(
        self, ctx: object, node_id: str, *, approve: bool, reason: str | None = None
    ) -> None:
        self.decided.append((node_id, approve, reason))

    async def patch_node_body(self, ctx: object, node_id: str, body: str) -> bool:
        self.edited.append((node_id, body))
        return node_id == "n1" and bool(body.strip())

    async def enact(self, ctx: object, proposal_id: str, executor: object) -> EnactmentPlan:
        self.enacted.append(proposal_id)
        return self.plan


@pytest.fixture
def repo() -> FakeAuthRepo:
    return FakeAuthRepo()


@pytest.fixture
def proposals() -> FakeProposals:
    return FakeProposals()


@pytest.fixture
def client(repo: FakeAuthRepo, proposals: FakeProposals) -> Iterator[TestClient]:
    settings = Settings(
        secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/none"
    )
    app = create_app(settings)
    with TestClient(app) as test_client:
        app.state.auth_repo = repo
        app.state.agent_proposals = proposals
        yield test_client


def login(client: TestClient, repo: FakeAuthRepo) -> None:
    key = asyncio.run(service.rotate_owner_key(repo))
    assert client.post("/api/auth/session", json={"owner_key": key}).status_code == 204


def test_proposals_require_owner(client: TestClient) -> None:
    assert client.get("/api/proposals").status_code == 401


def test_list_and_get_proposal(client: TestClient, repo: FakeAuthRepo) -> None:
    login(client, repo)
    listed = client.get("/api/proposals")
    assert listed.status_code == 200
    assert listed.json()[0]["title"] == "PCP is Dr. Lin"

    tree = client.get("/api/proposals/p1")
    assert tree.status_code == 200
    assert tree.json()["nodes"][0]["op"] == "add_note"

    assert client.get("/api/proposals/ghost").status_code == 404


def test_list_forwards_session_scope(
    client: TestClient, repo: FakeAuthRepo, proposals: FakeProposals
) -> None:
    login(client, repo)
    # Unscoped list passes no session — the see-everything inbox.
    assert client.get("/api/proposals").status_code == 200
    assert proposals.listed_session is None
    # A Full Brain chat scopes the inbox to its session id.
    assert client.get("/api/proposals", params={"session_id": "s-42"}).status_code == 200
    assert proposals.listed_session == "s-42"


def test_decide_and_enact(client: TestClient, repo: FakeAuthRepo, proposals: FakeProposals) -> None:
    login(client, repo)
    d = client.post("/api/proposals/p1/nodes/n1/decision", json={"decision": "approve"})
    assert d.status_code == 204
    assert proposals.decided == [("n1", True, None)]

    e = client.post("/api/proposals/p1/enact")
    assert e.status_code == 200
    payload = e.json()
    assert payload["enacted"] == ["n1"]
    assert payload["held"] == []
    # The enact now carries a server-authored outcome the PWA returns to the assistant.
    assert "Returned to assistant as 1 approval" in payload["outcome"]
    assert payload["failed"] == []
    assert proposals.enacted == ["p1"]


def test_enact_says_which_leaf_failed_and_why(
    client: TestClient, repo: FakeAuthRepo, proposals: FakeProposals
) -> None:
    """A leaf the executor refused comes back as failed with its reason, not as held: the
    card says the TV turned it away instead of "held, not run" (owner, 2026-12-23)."""
    login(client, repo)
    proposals.plan = EnactmentPlan(enactable=(), held=(), refused=(("n1", "the TV said no"),))
    payload = client.post("/api/proposals/p1/enact").json()
    assert payload["held"] == []
    assert payload["failed"] == [
        {"id": "n1", "label": "PCP is Dr. Lin", "reason": "the TV said no"}
    ]
    assert "didn't go through" in payload["outcome"]


def test_decline_forwards_reason(
    client: TestClient, repo: FakeAuthRepo, proposals: FakeProposals
) -> None:
    login(client, repo)
    d = client.post(
        "/api/proposals/p1/nodes/n1/decision",
        json={"decision": "reject", "reason": "wrong dose"},
    )
    assert d.status_code == 204
    assert proposals.decided == [("n1", False, "wrong dose")]


def test_edit_node_correct_in_place(
    client: TestClient, repo: FakeAuthRepo, proposals: FakeProposals
) -> None:
    login(client, repo)
    ok = client.post("/api/proposals/p1/nodes/n1/edit", json={"body": "HCTZ 25 mg daily"})
    assert ok.status_code == 204
    assert proposals.edited == [("n1", "HCTZ 25 mg daily")]
    # A node the repo won't patch (unknown / not an editable staged leaf) is a 404.
    miss = client.post("/api/proposals/p1/nodes/ghost/edit", json={"body": "x"})
    assert miss.status_code == 404


def test_edit_requires_owner(client: TestClient) -> None:
    assert client.post("/api/proposals/p1/nodes/n1/edit", json={"body": "x"}).status_code == 401
