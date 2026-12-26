import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { INLINE_KINDS, InlineProposal, castPlays, shownKeystrokes } from "./InlineProposal";
import type { EnactResult, ProposalDetail } from "./types";

describe("INLINE_KINDS", () => {
  it("acts a library-video removal inline (not shunted to the panel)", () => {
    expect(INLINE_KINDS.has("remove-library-video")).toBe(true);
  });

  it("acts every chat-staged kind inline except the intake-link mint editor", () => {
    // The Proposals panel is gone (owner, 2026-12-14): a kind left off this set is only
    // reachable through its chip's sheet, so the set must cover what chats stage.
    for (const kind of ["owner-prefs", "remove-research-report", "minecraft", "jcontrol"])
      expect(INLINE_KINDS.has(kind)).toBe(true);
    expect(INLINE_KINDS.has("intake-link")).toBe(false);
  });
});

// A two-med tree where a summary note depends on both meds — mirrors the approved
// mock (docs/mocks/inline-approvals/d-one-tree.html): editable med leaves + a
// dependent that goes "held" when a prerequisite is declined.
function detail(over: Partial<ProposalDetail> = {}): ProposalDetail {
  return {
    id: "p1",
    kind: "correction",
    status: "staged",
    domain: "health",
    title: "Update — BP meds",
    nodes: [
      {
        id: "l1",
        parent_id: null,
        type: "leaf",
        op: "add_note",
        label: "lisinopril",
        preview: { body: "10 mg daily" },
        deps: [],
        status: "pending",
      },
      {
        id: "l2",
        parent_id: null,
        type: "leaf",
        op: "add_note",
        label: "HCTZ",
        preview: { body: "12.5 mg daily" },
        deps: [],
        status: "pending",
      },
      {
        id: "l3",
        parent_id: null,
        type: "leaf",
        op: "add_note",
        label: "combination note",
        preview: { body: "on combination therapy" },
        deps: ["l1", "l2"],
        status: "pending",
      },
    ],
    ...over,
  };
}

const ok = (over: Partial<EnactResult> = {}): EnactResult => ({
  enacted: ["l1", "l2", "l3"],
  held: [],
  outcome: "Enacted 3 of 3 — 3 approved. Returned to assistant as 3 approvals.",
  ...over,
});

function renderCard(fns: {
  getProposal?: () => Promise<ProposalDetail>;
  decideNode?: ReturnType<typeof vi.fn>;
  editNode?: ReturnType<typeof vi.fn>;
  enactProposal?: ReturnType<typeof vi.fn>;
  onOutcome?: ReturnType<typeof vi.fn>;
  onEnacted?: ReturnType<typeof vi.fn>;
  chatBusy?: boolean;
}) {
  const decideNode = fns.decideNode ?? vi.fn(async () => undefined);
  const editNode = fns.editNode ?? vi.fn(async () => undefined);
  const enactProposal = fns.enactProposal ?? vi.fn(async () => ok());
  const onOutcome = fns.onOutcome ?? vi.fn(async () => true);
  const onEnacted = fns.onEnacted ?? vi.fn();
  render(
    <InlineProposal
      proposalId="p1"
      onOutcome={onOutcome}
      onEnacted={onEnacted}
      chatBusy={fns.chatBusy ?? false}
      getProposal={fns.getProposal ?? (async () => detail())}
      decideNode={decideNode}
      editNode={editNode}
      enactProposal={enactProposal}
    />,
  );
  return { decideNode, editNode, enactProposal, onOutcome, onEnacted };
}

describe("InlineProposal", () => {
  it("shows a standing-instruction change's whole rule, read-only", async () => {
    const prefs = (preview: Record<string, unknown>): ProposalDetail =>
      detail({
        kind: "owner-prefs",
        title: "Add standing instruction",
        nodes: [
          {
            id: "r1",
            parent_id: null,
            type: "leaf",
            op: "edit_owner_prefs",
            label: "Add standing instruction: Always answer in…",
            preview,
            deps: [],
            status: "pending",
          },
        ],
      });
    const { unmount } = render(
      <InlineProposal
        proposalId="p1"
        onOutcome={vi.fn(async () => true)}
        getProposal={vi.fn(async () => prefs({ edit: "add", text: "Always answer in metric." }))}
      />,
    );
    const rule = await screen.findByText("Always answer in metric.");
    expect(rule.closest("button")).toBeDisabled();
    unmount();
    // A removal names the rule it removes.
    render(
      <InlineProposal
        proposalId="p1"
        onOutcome={vi.fn(async () => true)}
        getProposal={vi.fn(async () => prefs({ edit: "remove", text: "", prev: "Be brief." }))}
      />,
    );
    expect(await screen.findByText("Be brief.")).toBeInTheDocument();
  });

  it("asks its title as a question, every leaf ticked, with one Approve for them all", async () => {
    renderCard({});
    expect(await screen.findByText("Update — BP meds?")).toBeInTheDocument();
    expect(screen.getByText("Needs your OK")).toBeInTheDocument();
    expect(screen.getByText("lisinopril")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Include lisinopril" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: "Approve 3" })).toBeEnabled();
  });

  it("approves in one tap: every leaf, the enact, and the outcome back to Jerv", async () => {
    const decideNode = vi.fn(async () => undefined);
    const enactProposal = vi.fn(async () => ok());
    const onOutcome = vi.fn(async () => true);
    const onEnacted = vi.fn();
    renderCard({ decideNode, enactProposal, onOutcome, onEnacted });

    fireEvent.click(await screen.findByRole("button", { name: "Approve 3" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalledWith("p1"));
    expect(decideNode).toHaveBeenCalledTimes(3);
    expect(decideNode).toHaveBeenCalledWith("p1", "l1", "approve");
    expect(onOutcome).toHaveBeenCalledWith(
      "Enacted 3 of 3 — 3 approved. Returned to assistant as 3 approvals.",
    );
    expect(onEnacted).toHaveBeenCalled();
    // Folds to the receipt.
    expect(await screen.findByText(/3 of 3 done · Jerv was told/)).toBeInTheDocument();
  });

  it("unticks a leaf with a reason, which rides the reject decision", async () => {
    const decideNode = vi.fn(async () => undefined);
    renderCard({ decideNode });

    // The combination note has nothing under it, so the ready count is unambiguous —
    // unticking a prerequisite would also hold l3.
    fireEvent.click(await screen.findByRole("button", { name: "Include combination note" }));
    const reason = await screen.findByLabelText("Reason for declining combination note");
    fireEvent.change(reason, { target: { value: "redundant" } });

    fireEvent.click(screen.getByRole("button", { name: "Approve 2" }));
    await waitFor(() => expect(decideNode).toHaveBeenCalledWith("p1", "l3", "reject", "redundant"));
    expect(decideNode).toHaveBeenCalledWith("p1", "l1", "approve");
  });

  it("corrects a value in place, which edits before approving", async () => {
    const decideNode = vi.fn(async () => undefined);
    const editNode = vi.fn(async () => undefined);
    renderCard({ decideNode, editNode });

    fireEvent.click(await screen.findByRole("button", { name: "Correct HCTZ" }));
    const input = await screen.findByLabelText("Correct HCTZ");
    fireEvent.change(input, { target: { value: "25 mg daily" } });
    fireEvent.blur(input);
    expect(await screen.findByText(/· edited/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Approve 3" }));
    await waitFor(() => expect(editNode).toHaveBeenCalledWith("p1", "l2", "25 mg daily"));
    expect(decideNode).toHaveBeenCalledWith("p1", "l2", "approve");
  });

  it("holds a dependent when its prerequisite is unticked, and doesn't count it", async () => {
    renderCard({});
    fireEvent.click(await screen.findByRole("button", { name: "Include lisinopril" }));
    expect(await screen.findByText("Waits on one you unticked")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve 1" })).toBeInTheDocument();
  });

  it("says in the receipt when the server held a leaf", async () => {
    renderCard({ enactProposal: vi.fn(async () => ok({ enacted: ["l1", "l2"], held: ["l3"] })) });
    fireEvent.click(await screen.findByRole("button", { name: "Approve 3" }));
    expect(await screen.findByText(/1 waited on a no/)).toBeInTheDocument();
  });

  it("renders grouped leaves and an untick inside a group still reaches enact", async () => {
    const grouped = detail({
      nodes: [
        {
          id: "g1",
          parent_id: null,
          type: "group",
          op: "",
          label: "Medications",
          preview: {},
          deps: [],
          status: "pending",
        },
        {
          id: "m1",
          parent_id: "g1",
          type: "leaf",
          op: "add_note",
          label: "lisinopril",
          preview: { body: "10 mg" },
          deps: [],
          status: "pending",
        },
        {
          id: "m2",
          parent_id: "g1",
          type: "leaf",
          op: "add_note",
          label: "HCTZ",
          preview: { body: "12.5 mg" },
          deps: [],
          status: "pending",
        },
      ],
    });
    const decideNode = vi.fn(async () => undefined);
    renderCard({ getProposal: async () => grouped, decideNode });
    expect(await screen.findByText("Medications")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Include HCTZ" }));
    const reason = await screen.findByLabelText("Reason for declining HCTZ");
    fireEvent.change(reason, { target: { value: "not taking" } });
    fireEvent.click(screen.getByRole("button", { name: "Approve 1" }));
    await waitFor(() =>
      expect(decideNode).toHaveBeenCalledWith("p1", "m2", "reject", "not taking"),
    );
    expect(decideNode).toHaveBeenCalledWith("p1", "m1", "approve");
  });

  it("reverting a correction to the original value drops the edit (no editNode call)", async () => {
    const editNode = vi.fn(async () => undefined);
    renderCard({ editNode });
    fireEvent.click(await screen.findByRole("button", { name: "Correct HCTZ" }));
    let input = await screen.findByLabelText("Correct HCTZ");
    fireEvent.change(input, { target: { value: "25 mg daily" } });
    fireEvent.blur(input);
    expect(await screen.findByText(/· edited/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Correct HCTZ" }));
    input = await screen.findByLabelText("Correct HCTZ");
    fireEvent.change(input, { target: { value: "12.5 mg daily" } });
    fireEvent.blur(input);
    await waitFor(() => expect(screen.queryByText(/· edited/)).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Approve 3" }));
    await waitFor(() => expect(screen.getByText(/Jerv was told/)).toBeInTheDocument());
    expect(editNode).not.toHaveBeenCalled();
  });

  it("edits a leaf's body BEFORE enacting it (order matters for provenance)", async () => {
    const editNode = vi.fn(async () => undefined);
    const enactProposal = vi.fn(async () => ok());
    renderCard({ editNode, enactProposal });
    fireEvent.click(await screen.findByRole("button", { name: "Correct HCTZ" }));
    const input = await screen.findByLabelText("Correct HCTZ");
    fireEvent.change(input, { target: { value: "25 mg daily" } });
    fireEvent.blur(input);
    fireEvent.click(screen.getByRole("button", { name: "Approve 3" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalled());
    const editOrder = editNode.mock.invocationCallOrder[0] ?? Number.MAX_SAFE_INTEGER;
    const enactOrder = enactProposal.mock.invocationCallOrder[0] ?? 0;
    expect(editOrder).toBeLessThan(enactOrder);
  });

  it("renders a merge leaf as its two entity chips, not a uuid sentence", async () => {
    const merge = detail({
      kind: "merge",
      title: "Merge duplicates",
      nodes: [
        {
          id: "m1",
          parent_id: null,
          type: "leaf",
          op: "merge_entities",
          label: 'Merge "Bob" and "Robert"',
          preview: {
            name_a: "Bob Smith",
            name_b: "Robert Smith",
            kind_a: "Person",
            kind_b: "Person",
            keep_name: "Robert Smith",
          },
          deps: [],
          status: "pending",
        },
      ],
    });
    const decideNode = vi.fn(async () => undefined);
    renderCard({ getProposal: async () => merge, decideNode });
    expect(await screen.findByText("Bob Smith")).toBeInTheDocument();
    expect(screen.getByText("Robert Smith")).toBeInTheDocument();
    // The spelling the survivor takes is part of what Approve does.
    expect(screen.getByText("named “Robert Smith”")).toBeInTheDocument();
    // One leaf: the card's own no declines it.
    fireEvent.click(screen.getByRole("button", { name: "Decline" }));
    await waitFor(() => expect(decideNode).toHaveBeenCalledWith("p1", "m1", "reject", undefined));
  });

  it("disables its yes and no while a chat turn is streaming, so the outcome isn't dropped", async () => {
    renderCard({ chatBusy: true });
    expect(await screen.findByRole("button", { name: "Approve 3" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Decline all" })).toBeDisabled();
  });

  it("Try again re-ticks only the leaves that failed, never one the owner unticked", async () => {
    const decideNode = vi.fn(async () => undefined);
    const enactProposal = vi.fn(async () =>
      ok({
        enacted: [],
        held: [],
        failed: [
          { id: "l1", label: "lisinopril", reason: "gone" },
          { id: "l2", label: "HCTZ", reason: "gone" },
        ],
      }),
    );
    renderCard({ decideNode, enactProposal });
    fireEvent.click(await screen.findByRole("button", { name: "Include combination note" }));
    fireEvent.click(screen.getByRole("button", { name: "Approve 2" }));
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Include combination note" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
    expect(screen.getByRole("button", { name: "Approve 2" })).toBeEnabled();
  });

  it("tells the truth when the outcome couldn't be sent (turn dropped)", async () => {
    renderCard({ onOutcome: vi.fn(async () => false) });
    fireEvent.click(await screen.findByRole("button", { name: "Approve 3" }));
    expect(await screen.findByText(/Jerv hears this after the current reply/)).toBeInTheDocument();
  });
});

describe("a JControl card", () => {
  const card = (): ProposalDetail => ({
    id: "p1",
    kind: "jcontrol",
    status: "staged",
    domain: "general",
    title: "Press win+r on Desk PC",
    nodes: [
      {
        id: "k1",
        parent_id: null,
        type: "leaf",
        op: "jcontrol_act",
        label: "Press win+r on Desk PC",
        preview: { tool: "key_press", keys: "win+r" },
        deps: [],
        status: "pending",
      },
    ],
  });

  function renderJControl(grant = vi.fn(async () => undefined)) {
    const decideNode = vi.fn(async () => undefined);
    const enactProposal = vi.fn(async () => ok({ enacted: ["k1"] }));
    render(
      <InlineProposal
        proposalId="p1"
        onOutcome={vi.fn(async () => true)}
        getProposal={async () => card()}
        decideNode={decideNode}
        editNode={vi.fn(async () => undefined)}
        enactProposal={enactProposal}
        grantJControl={grant}
      />,
    );
    return { decideNode, enactProposal, grant };
  }

  it("is acted on inline", () => {
    expect(INLINE_KINDS.has("jcontrol")).toBe(true);
  });

  it("shows a click on the screenshot it would land on", async () => {
    const click = card();
    click.nodes = click.nodes.map((n) => ({
      ...n,
      label: "Click on Desk PC",
      preview: { tool: "mouse_click", at: [250, 500], image: "img-1", x: 500, y: 500 },
    }));
    const { container } = render(
      <InlineProposal
        proposalId="p1"
        onOutcome={vi.fn(async () => true)}
        getProposal={async () => click}
      />,
    );
    const img = await screen.findByAltText("Where: Click on Desk PC");
    expect(img.getAttribute("src")).toContain("img-1");
    const ring = container.querySelector<HTMLElement>(".ip-click-ring");
    expect(ring?.style.left).toBe("25%");
    expect(ring?.style.top).toBe("50%");
  });

  it("shows no picture for a point it can't place", async () => {
    const click = card();
    click.nodes = click.nodes.map((n) => ({ ...n, preview: { at: [2000, 1], image: "img-1" } }));
    render(
      <InlineProposal
        proposalId="p1"
        onOutcome={vi.fn(async () => true)}
        getProposal={async () => click}
      />,
    );
    await screen.findByText("Press win+r on Desk PC?");
    expect(screen.queryByAltText(/^Where:/)).toBeNull();
  });

  it("approves just once in one tap, with no grant", async () => {
    const { decideNode, enactProposal, grant } = renderJControl();
    fireEvent.click(await screen.findByRole("button", { name: "Do it" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalledWith("p1"));
    expect(decideNode).toHaveBeenCalledWith("p1", "k1", "approve");
    expect(grant).not.toHaveBeenCalled();
  });

  it.each([
    ["5 min", 5],
    ["30 min", 30],
    ["This chat", null],
  ])("grants %s before it runs", async (label, minutes) => {
    const order: string[] = [];
    const grant = vi.fn(async () => {
      order.push("grant");
    });
    const { enactProposal } = renderJControl(grant);
    enactProposal.mockImplementation(async () => {
      order.push("enact");
      return ok({ enacted: ["k1"] });
    });
    fireEvent.click(await screen.findByRole("button", { name: label }));
    fireEvent.click(screen.getByRole("button", { name: "Do it" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalled());
    expect(grant).toHaveBeenCalledWith("p1", minutes);
    expect(order).toEqual(["grant", "enact"]);
  });

  it("runs nothing when the grant fails", async () => {
    const { enactProposal } = renderJControl(
      vi.fn(async () => {
        throw new Error("down");
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "5 min" }));
    fireEvent.click(screen.getByRole("button", { name: "Do it" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Do it" })).toBeEnabled());
    expect(enactProposal).not.toHaveBeenCalled();
  });

  it("declines in one tap of its plain no, and says so", async () => {
    const { decideNode, enactProposal, grant } = renderJControl();
    enactProposal.mockImplementation(async () => ok({ enacted: [], outcome: "" }));
    fireEvent.click(await screen.findByRole("button", { name: "Don't" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalled());
    expect(decideNode).toHaveBeenCalledWith("p1", "k1", "reject", undefined);
    expect(grant).not.toHaveBeenCalled();
    expect(await screen.findByText(/You said no · Jerv was told/)).toBeInTheDocument();
  });

  it.each([
    ["rejected", "You said no"],
    ["enacted", "You said yes"],
  ])("reopened after it was %s, offers nothing", async (status, said) => {
    render(
      <InlineProposal
        proposalId="p1"
        onOutcome={vi.fn(async () => true)}
        getProposal={async () => ({ ...card(), status })}
      />,
    );
    expect(await screen.findByText(said)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Do it" })).toBeNull();
  });

  it("says a grant frees the chat from asking, screens included, once one is picked", async () => {
    renderJControl();
    await screen.findByRole("button", { name: "Do it" });
    expect(screen.queryByText(/including when a screen tells it to/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "30 min" }));
    expect(screen.getByText(/including when a screen tells it to/)).toBeInTheDocument();
  });

  it("shows each newline as the Enter it presses, and each tab", () => {
    expect(shownKeystrokes("dir\ncls\tx")).toBe("dir⏎\ncls⇥x");
    expect(shownKeystrokes("a\r\nb")).toBe("a⏎\nb");
  });
});

describe("a camera card", () => {
  const card = (): ProposalDetail => ({
    id: "p3",
    kind: "camera-talk",
    status: "staged",
    domain: "general",
    title: "Let this chat talk and listen through camera Porch",
    nodes: [
      {
        id: "k1",
        parent_id: null,
        type: "leaf",
        op: "camera_talk_grant",
        label: "Let this chat talk and listen through camera Porch",
        preview: { camera_id: "a1b2c3d4e5f6", camera: "Porch", taking_over: false },
        deps: [],
        status: "pending",
      },
    ],
  });

  function renderCamera(grant = vi.fn(async () => undefined)) {
    const decideNode = vi.fn(async () => undefined);
    const enactProposal = vi.fn(async () => ok({ enacted: ["k1"] }));
    render(
      <InlineProposal
        proposalId="p3"
        onOutcome={vi.fn(async () => true)}
        getProposal={async () => card()}
        decideNode={decideNode}
        editNode={vi.fn(async () => undefined)}
        enactProposal={enactProposal}
        grantCameraTalk={grant}
      />,
    );
    return { decideNode, enactProposal, grant };
  }

  it("is acted on inline with the four time choices on one bar, an hour picked", async () => {
    expect(INLINE_KINDS.has("camera-talk")).toBe(true);
    renderCamera();
    for (const label of ["15 min", "4 hours", "This chat"])
      expect(await screen.findByRole("button", { name: label })).toHaveAttribute(
        "aria-pressed",
        "false",
      );
    expect(screen.getByRole("button", { name: "1 hour" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText("Ask again")).toBeNull();
    expect(screen.getByText(/loses it/)).toBeInTheDocument();
  });

  it("lends the camera for the picked time before it enacts", async () => {
    const order: string[] = [];
    const grant = vi.fn(async () => {
      order.push("grant");
    });
    const { enactProposal, decideNode } = renderCamera(grant);
    enactProposal.mockImplementation(async () => {
      order.push("enact");
      return ok({ enacted: ["k1"] });
    });
    fireEvent.click(await screen.findByRole("button", { name: "Allow for 1 hour" }));
    await waitFor(() => expect(order).toEqual(["grant", "enact"]));
    expect(grant).toHaveBeenCalledWith("p3", 60);
    expect(decideNode).toHaveBeenCalledWith("p3", "k1", "approve");
  });

  it("lends it for this chat with a null time", async () => {
    const { grant } = renderCamera();
    fireEvent.click(await screen.findByRole("button", { name: "This chat" }));
    fireEvent.click(screen.getByRole("button", { name: "Allow for this chat" }));
    await waitFor(() => expect(grant).toHaveBeenCalledWith("p3", null));
  });

  it("enacts nothing when the grant fails", async () => {
    const { enactProposal } = renderCamera(
      vi.fn(async () => {
        throw new Error("offline");
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "15 min" }));
    fireEvent.click(screen.getByRole("button", { name: "Allow for 15 min" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Allow for 15 min" })).toBeEnabled(),
    );
    expect(enactProposal).not.toHaveBeenCalled();
  });
});

describe("a card switching a camera on in the chat", () => {
  it("has no time to pick and lends no microphone", async () => {
    const grant = vi.fn(async () => undefined);
    const enactProposal = vi.fn(async () => ok({ enacted: ["s1"] }));
    render(
      <InlineProposal
        proposalId="p4"
        onOutcome={vi.fn(async () => true)}
        getProposal={async () => ({
          id: "p4",
          kind: "camera-talk",
          status: "staged",
          domain: "general",
          title: "Let this chat use camera Porch",
          nodes: [
            {
              id: "s1",
              parent_id: null,
              type: "leaf",
              op: "camera_chat_on",
              label: "Let this chat use camera Porch",
              preview: { camera_id: "a1b2c3d4e5f6", camera: "Porch", access: "see" },
              deps: [],
              status: "pending",
            },
          ],
        })}
        decideNode={vi.fn(async () => undefined)}
        editNode={vi.fn(async () => undefined)}
        enactProposal={enactProposal}
        grantCameraTalk={grant}
      />,
    );
    expect(await screen.findByRole("button", { name: "Allow" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "1 hour" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Allow" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalled());
    expect(grant).not.toHaveBeenCalled();
  });
});

describe("a cast card", () => {
  const card = (woke = false): ProposalDetail => ({
    id: "p2",
    kind: "cast",
    status: "staged",
    domain: "general",
    title: "Play YouTube on Parents",
    nodes: [
      {
        id: "c1",
        parent_id: null,
        type: "leaf",
        op: "cast_frame",
        label: "Play YouTube on Parents",
        preview: {
          tv_id: "tv-p",
          tv_name: "Parents",
          image: "img-9",
          woke,
          title: "Starbase live pad cam",
        },
        deps: [],
        status: "pending",
      },
    ],
  });

  function renderCast(
    woke = false,
    grant = vi.fn(async () => undefined),
    enacted: EnactResult = ok({ enacted: ["c1"] }),
  ) {
    const decideNode = vi.fn(async () => undefined);
    const enactProposal = vi.fn(async () => enacted);
    render(
      <InlineProposal
        proposalId="p2"
        onOutcome={vi.fn(async () => true)}
        getProposal={async () => card(woke)}
        decideNode={decideNode}
        editNode={vi.fn(async () => undefined)}
        enactProposal={enactProposal}
        grantCast={grant}
      />,
    );
    return { decideNode, enactProposal, grant };
  }

  it("asks it, showing the frame the TV gets and what it is, without repeating the label", async () => {
    expect(INLINE_KINDS.has("cast")).toBe(true);
    renderCast();
    expect(await screen.findByText("Play YouTube on Parents?")).toBeInTheDocument();
    const img = screen.getByAltText("What goes on the TV: Play YouTube on Parents");
    expect(img.getAttribute("src")).toContain("img-9");
    expect(screen.getByText("Starbase live pad cam")).toBeInTheDocument();
    expect(screen.getAllByText(/Play YouTube on Parents/)).toHaveLength(1);
    expect(screen.queryByText(/stays on/)).toBeNull();
  });

  it("says an off TV will wake and stay on", async () => {
    renderCast(true);
    expect(await screen.findByText(/turns it on, and it stays on/)).toBeInTheDocument();
  });

  it("casts in one tap, asking again next time by default", async () => {
    const { decideNode, enactProposal, grant } = renderCast();
    expect(await screen.findByRole("button", { name: "Ask me again" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(screen.getByRole("button", { name: "Cast to Parents" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalledWith("p2"));
    expect(decideNode).toHaveBeenCalledWith("p2", "c1", "approve");
    expect(grant).not.toHaveBeenCalled();
    expect(await screen.findByText(/You said yes · Jerv was told/)).toBeInTheDocument();
  });

  it("grants the chat that TV before it casts", async () => {
    const order: string[] = [];
    const grant = vi.fn(async () => {
      order.push("grant");
    });
    const { enactProposal } = renderCast(false, grant);
    enactProposal.mockImplementation(async () => {
      order.push("enact");
      return ok({ enacted: ["c1"] });
    });
    fireEvent.click(await screen.findByRole("button", { name: "Don't ask in this chat" }));
    fireEvent.click(screen.getByRole("button", { name: "Cast to Parents" }));
    await waitFor(() => expect(order).toEqual(["grant", "enact"]));
    expect(grant).toHaveBeenCalledWith("p2");
  });

  it("casts nothing when the grant fails", async () => {
    const { enactProposal } = renderCast(
      false,
      vi.fn(async () => {
        throw new Error("409");
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Don't ask in this chat" }));
    fireEvent.click(screen.getByRole("button", { name: "Cast to Parents" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Cast to Parents" })).not.toBeDisabled(),
    );
    expect(enactProposal).not.toHaveBeenCalled();
  });

  it("says the TV turned it away, why, and offers to try again", async () => {
    // What happened on 2026-12-23: the tap landed, the TV refused, and the card said
    // "Enacted 0 operations · 1 held".
    const { enactProposal } = renderCast(
      false,
      undefined,
      ok({
        enacted: [],
        held: [],
        failed: [
          {
            id: "c1",
            label: "Play YouTube on Parents",
            reason: "the TV's YouTube app didn't take it (AppNotReady).",
          },
        ],
        outcome: "Approved “Play YouTube on Parents”, but it didn't go through",
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Cast to Parents" }));
    expect(await screen.findByText("Didn't work: Play YouTube on Parents")).toBeInTheDocument();
    expect(
      screen.getByText(/The TV's YouTube app didn't take it \(AppNotReady\)\. Nothing ran\./),
    ).toBeInTheDocument();
    expect(screen.queryByText(/held/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    fireEvent.click(await screen.findByRole("button", { name: "Cast to Parents" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalledTimes(2));
  });
});

describe("castPlays", () => {
  it("says what a cast with sound or motion plays, and for how long", () => {
    expect(castPlays({ video: "genvideo:1", runs_s: 240 })).toBe(
      "Plays the video, with its sound · 4 min",
    );
    expect(castPlays({ sound: "music:1", runs_s: 45 })).toBe(
      "Plays the track over this picture · 45 s",
    );
    expect(castPlays({ say: "Dinner is ready", runs_s: 3 })).toBe("Says it aloud · 3 s");
    expect(castPlays({ say: "", sound: "", video: "" })).toBe("");
    expect(castPlays({ youtube: "dQw4w9WgXcQ", runs_s: null })).toBe(
      "Plays it in the TV's YouTube app, until it ends",
    );
  });
});
