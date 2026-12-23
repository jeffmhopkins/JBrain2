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

  it("renders the leaves, defaults all approved, and shows the ready tally", async () => {
    renderCard({});
    expect(await screen.findByText("Update — BP meds")).toBeInTheDocument();
    expect(screen.getByText("lisinopril")).toBeInTheDocument();
    // 3 of 3 ready by default.
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText(/of 3 ready/)).toBeInTheDocument();
  });

  it("double-taps Enact: arms first, then approves every leaf, enacts, and returns the outcome", async () => {
    const decideNode = vi.fn(async () => undefined);
    const enactProposal = vi.fn(async () => ok());
    const onOutcome = vi.fn(async () => true);
    const onEnacted = vi.fn();
    renderCard({ decideNode, enactProposal, onOutcome, onEnacted });

    const btn = await screen.findByRole("button", { name: /^Enact 3$/ });
    fireEvent.click(btn); // arm
    expect(await screen.findByRole("button", { name: /Tap to enact 3/ })).toBeInTheDocument();
    expect(enactProposal).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Tap to enact 3/ })); // enact
    await waitFor(() => expect(enactProposal).toHaveBeenCalledWith("p1"));
    expect(decideNode).toHaveBeenCalledTimes(3);
    expect(decideNode).toHaveBeenCalledWith("p1", "l1", "approve");
    expect(onOutcome).toHaveBeenCalledWith(
      "Enacted 3 of 3 — 3 approved. Returned to assistant as 3 approvals.",
    );
    expect(onEnacted).toHaveBeenCalled();
    // Collapses to the resolved line.
    expect(await screen.findByText(/one message sent to the assistant/)).toBeInTheDocument();
  });

  it("declines a leaf with a reason, which rides the reject decision", async () => {
    const decideNode = vi.fn(async () => undefined);
    renderCard({ decideNode });

    // Decline the combination note (a dependent with nothing under it) so the ready
    // count is unambiguous — declining a prerequisite would additionally hold l3.
    fireEvent.click(await screen.findByRole("button", { name: "Decline combination note" }));
    const reason = await screen.findByLabelText("Reason for declining combination note");
    fireEvent.change(reason, { target: { value: "redundant" } });

    fireEvent.click(screen.getByRole("button", { name: /^Enact 2$/ }));
    fireEvent.click(screen.getByRole("button", { name: /Tap to enact 2/ }));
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

    fireEvent.click(screen.getByRole("button", { name: /^Enact 3$/ }));
    fireEvent.click(screen.getByRole("button", { name: /Tap to enact 3/ }));
    await waitFor(() => expect(editNode).toHaveBeenCalledWith("p1", "l2", "25 mg daily"));
    expect(decideNode).toHaveBeenCalledWith("p1", "l2", "approve");
  });

  it("holds a dependent when its prerequisite is declined (held not counted as ready)", async () => {
    renderCard({});
    // Decline l1 → l3 (deps l1,l2) becomes held.
    fireEvent.click(await screen.findByRole("button", { name: "Decline lisinopril" }));
    expect(await screen.findByText(/a prerequisite is declined/)).toBeInTheDocument();
    // ready drops to 1 (only l2), 1 declined, 1 held.
    expect(screen.getByText(/of 3 ready/)).toBeInTheDocument();
    expect(screen.getByText(/1 declined/)).toBeInTheDocument();
    expect(screen.getByText(/1 held/)).toBeInTheDocument();
  });

  it("shows a held count in the resolved line when the server holds a leaf", async () => {
    renderCard({ enactProposal: vi.fn(async () => ok({ enacted: ["l1", "l2"], held: ["l3"] })) });
    fireEvent.click(await screen.findByRole("button", { name: /^Enact 3$/ }));
    fireEvent.click(screen.getByRole("button", { name: /Tap to enact 3/ }));
    expect(await screen.findByText(/1 held/)).toBeInTheDocument();
  });

  it("renders grouped leaves and a decline inside a group still reaches enact", async () => {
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

    fireEvent.click(screen.getByRole("button", { name: "Decline HCTZ" }));
    const reason = await screen.findByLabelText("Reason for declining HCTZ");
    fireEvent.change(reason, { target: { value: "not taking" } });
    fireEvent.click(screen.getByRole("button", { name: /^Enact 1$/ }));
    fireEvent.click(screen.getByRole("button", { name: /Tap to enact 1/ }));
    await waitFor(() =>
      expect(decideNode).toHaveBeenCalledWith("p1", "m2", "reject", "not taking"),
    );
    expect(decideNode).toHaveBeenCalledWith("p1", "m1", "approve");
  });

  it("reverting a correction to the original value drops the edit (no editNode call)", async () => {
    const editNode = vi.fn(async () => undefined);
    renderCard({ editNode });
    // Edit HCTZ, then edit it back to the original.
    fireEvent.click(await screen.findByRole("button", { name: "Correct HCTZ" }));
    let input = await screen.findByLabelText("Correct HCTZ");
    fireEvent.change(input, { target: { value: "25 mg daily" } });
    fireEvent.blur(input);
    expect(await screen.findByText(/· edited/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Correct HCTZ" }));
    input = await screen.findByLabelText("Correct HCTZ");
    fireEvent.change(input, { target: { value: "12.5 mg daily" } });
    fireEvent.blur(input);
    // The "· edited" marker is gone and enact never calls editNode.
    await waitFor(() => expect(screen.queryByText(/· edited/)).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /^Enact 3$/ }));
    fireEvent.click(screen.getByRole("button", { name: /Tap to enact 3/ }));
    await waitFor(() => expect(screen.getByText(/message sent/)).toBeInTheDocument());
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
    fireEvent.click(screen.getByRole("button", { name: /^Enact 3$/ }));
    fireEvent.click(screen.getByRole("button", { name: /Tap to enact 3/ }));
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
    renderCard({ getProposal: async () => merge });
    expect(await screen.findByText("Bob Smith")).toBeInTheDocument();
    expect(screen.getByText("Robert Smith")).toBeInTheDocument();
    // The spelling the survivor takes is part of what Approve does.
    expect(screen.getByText("named “Robert Smith”")).toBeInTheDocument();
    // Still decidable inline.
    expect(
      screen.getByRole("button", { name: 'Decline Merge "Bob" and "Robert"' }),
    ).toBeInTheDocument();
  });

  it("disables Enact while a chat turn is streaming, so the outcome isn't dropped", async () => {
    renderCard({ chatBusy: true });
    const btn = await screen.findByRole("button", { name: /^Enact 3$/ });
    expect(btn).toBeDisabled();
  });

  it("tells the truth when the outcome couldn't be sent (turn dropped)", async () => {
    renderCard({ onOutcome: vi.fn(async () => false) });
    fireEvent.click(await screen.findByRole("button", { name: /^Enact 3$/ }));
    fireEvent.click(screen.getByRole("button", { name: /Tap to enact 3/ }));
    expect(await screen.findByText(/will hear this after the current reply/)).toBeInTheDocument();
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
    await screen.findByText("Press win+r on Desk PC", { selector: ".ip-leaf-label" });
    expect(screen.queryByAltText(/^Where:/)).toBeNull();
  });

  it("approves just once in one tap, with no grant", async () => {
    const { decideNode, enactProposal, grant } = renderJControl();
    fireEvent.click(await screen.findByRole("button", { name: "Approve just once" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalledWith("p1"));
    expect(decideNode).toHaveBeenCalledWith("p1", "k1", "approve");
    expect(grant).not.toHaveBeenCalled();
  });

  it.each([
    ["for 5 minutes", 5],
    ["for 30 minutes", 30],
    ["in this chat", null],
  ])("grants %s before it runs", async (said, minutes) => {
    const order: string[] = [];
    const grant = vi.fn(async () => {
      order.push("grant");
    });
    const { enactProposal } = renderJControl(grant);
    enactProposal.mockImplementation(async () => {
      order.push("enact");
      return ok({ enacted: ["k1"] });
    });
    fireEvent.click(
      await screen.findByRole("button", { name: `Approve, and don't ask again ${said}` }),
    );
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
    fireEvent.click(await screen.findByRole("button", { name: /for 5 minutes/ }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Approve just once" })).toBeEnabled(),
    );
    expect(enactProposal).not.toHaveBeenCalled();
  });

  it("declines with the X, then one Decline tap, and says so", async () => {
    const { decideNode, enactProposal, grant } = renderJControl();
    enactProposal.mockImplementation(async () => ok({ enacted: [], outcome: "" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Decline Press/ }));
    fireEvent.click(screen.getByRole("button", { name: "Decline" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalled());
    expect(decideNode).toHaveBeenCalledWith("p1", "k1", "reject", undefined);
    expect(grant).not.toHaveBeenCalled();
    expect(await screen.findByText("Declined")).toBeInTheDocument();
  });

  it.each([
    ["rejected", "declined"],
    ["enacted", "approved"],
  ])("reopened after it was %s, offers nothing", async (status, said) => {
    render(
      <InlineProposal
        proposalId="p1"
        onOutcome={vi.fn(async () => true)}
        getProposal={async () => ({ ...card(), status })}
      />,
    );
    expect(await screen.findByText(said)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve just once" })).toBeNull();
  });

  it("says a grant frees the chat from asking, screens included", async () => {
    renderJControl();
    expect(await screen.findByText(/including when a screen tells it to/)).toBeInTheDocument();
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

  it("is acted on inline with the four time choices and no just-once", async () => {
    expect(INLINE_KINDS.has("camera-talk")).toBe(true);
    renderCamera();
    const buttons = await screen.findAllByRole("button", { name: /^Lend the camera/ });
    expect(buttons.map((b) => b.textContent)).toEqual(["15 min", "1 hour", "4 hours", "This chat"]);
    expect(screen.queryByText("Just once")).toBeNull();
    expect(screen.getByText(/until the time runs out/)).toBeInTheDocument();
  });

  it("lends the camera for the chosen time before it enacts", async () => {
    const order: string[] = [];
    const grant = vi.fn(async () => {
      order.push("grant");
    });
    const { enactProposal, decideNode } = renderCamera(grant);
    enactProposal.mockImplementation(async () => {
      order.push("enact");
      return ok({ enacted: ["k1"] });
    });
    fireEvent.click(
      await screen.findByRole("button", { name: "Lend the camera to this chat for 1 hour" }),
    );
    await waitFor(() => expect(order).toEqual(["grant", "enact"]));
    expect(grant).toHaveBeenCalledWith("p3", 60);
    expect(decideNode).toHaveBeenCalledWith("p3", "k1", "approve");
  });

  it("lends it for this chat with a null time", async () => {
    const { grant } = renderCamera();
    fireEvent.click(await screen.findByRole("button", { name: "Lend the camera to this chat" }));
    await waitFor(() => expect(grant).toHaveBeenCalledWith("p3", null));
  });

  it("enacts nothing when the grant fails", async () => {
    const { enactProposal } = renderCamera(
      vi.fn(async () => {
        throw new Error("offline");
      }),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Lend the camera to this chat for 15 min" }),
    );
    await waitFor(() => expect(enactProposal).not.toHaveBeenCalled());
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
    fireEvent.click(await screen.findByRole("button", { name: "Enact 1" }));
    fireEvent.click(await screen.findByRole("button", { name: "Tap to enact 1" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: /^Lend the camera/ })).toBeNull();
    expect(grant).not.toHaveBeenCalled();
  });
});

describe("a cast card", () => {
  const card = (woke = false): ProposalDetail => ({
    id: "p2",
    kind: "cast",
    status: "staged",
    domain: "general",
    title: "Cast to Parents",
    nodes: [
      {
        id: "c1",
        parent_id: null,
        type: "leaf",
        op: "cast_frame",
        label: "Cast to Parents",
        preview: { tv_id: "tv-p", tv_name: "Parents", image: "img-9", woke },
        deps: [],
        status: "pending",
      },
    ],
  });

  function renderCast(woke = false, grant = vi.fn(async () => undefined)) {
    const decideNode = vi.fn(async () => undefined);
    const enactProposal = vi.fn(async () => ok({ enacted: ["c1"] }));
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

  it("is acted on inline, showing the frame the TV gets", async () => {
    expect(INLINE_KINDS.has("cast")).toBe(true);
    renderCast();
    const img = await screen.findByAltText("What goes on the TV: Cast to Parents");
    expect(img.getAttribute("src")).toContain("img-9");
    expect(screen.queryByText(/stays on/)).toBeNull();
  });

  it("says an off TV will wake and stay on", async () => {
    renderCast(true);
    expect(await screen.findByText(/turns it on, and it stays on/)).toBeInTheDocument();
  });

  it("casts once in one tap, with no grant", async () => {
    const { decideNode, enactProposal, grant } = renderCast();
    fireEvent.click(await screen.findByRole("button", { name: "Cast just once" }));
    await waitFor(() => expect(enactProposal).toHaveBeenCalledWith("p2"));
    expect(decideNode).toHaveBeenCalledWith("p2", "c1", "approve");
    expect(grant).not.toHaveBeenCalled();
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
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Cast, and don't ask again for this TV in this chat",
      }),
    );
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
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Cast, and don't ask again for this TV in this chat",
      }),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Cast just once" })).not.toBeDisabled(),
    );
    expect(enactProposal).not.toHaveBeenCalled();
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
