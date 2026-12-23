import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { closeTopModalLayer } from "../backLayers";
import type { ExternalSession } from "../externalLlm";
import { setPublicOrigin } from "../publicOrigin";
import { ExternalLlmCard, externalEndpointUrl } from "./ExternalLlmCard";

const ROW: ExternalSession = {
  id: "ext-1",
  label: "Claude on the laptop",
  enabled: false,
  created_at: "2026-12-20T00:00:00Z",
  expires_at: null,
  last_used_at: null,
  in_tokens: 1000,
  out_tokens: 234,
  requests: 7,
};

afterEach(() => {
  vi.restoreAllMocks();
  setPublicOrigin(null);
});

// The External LLM endpoints lived in jcode's launcher; with jcode retired (C5) Settings →
// Access is their only way in, so losing this card would strand every live endpoint.
describe("ExternalLlmCard", () => {
  it("lists the endpoints and opens one's screen without a secret", async () => {
    vi.spyOn(api, "externalSessions").mockResolvedValue([ROW]);
    render(<ExternalLlmCard />);
    const list = await screen.findByRole("list", { name: "External LLM endpoints" });
    const row = within(list).getByRole("button", { name: /Claude on the laptop/ });
    expect(row).toHaveTextContent("off · 7 req · 1,234 tok");

    fireEvent.click(row);
    expect(screen.getByRole("switch", { name: "Enabled" })).toHaveAttribute(
      "aria-checked",
      "false",
    );
    expect(screen.queryByLabelText("Access token")).toBeNull();
  });

  it("creates an endpoint and shows its one-time secret on its screen", async () => {
    const sessions = vi.spyOn(api, "externalSessions").mockResolvedValue([]);
    const mint = vi.spyOn(api, "externalMint").mockResolvedValue({
      id: "ext-9",
      label: "phone",
      expires_at: null,
      token: "sk-once",
      url: "ignored",
    });
    render(<ExternalLlmCard />);
    await waitFor(() => expect(sessions).toHaveBeenCalledTimes(1));
    fireEvent.change(screen.getByLabelText("Endpoint label"), { target: { value: " phone " } });
    fireEvent.click(screen.getByRole("button", { name: "Create endpoint" }));

    expect(await screen.findByDisplayValue("sk-once")).toBeInTheDocument();
    expect(mint).toHaveBeenCalledWith("phone");
    // The list refreshes behind the screen so the new row is there on the way back.
    await waitFor(() => expect(sessions).toHaveBeenCalledTimes(2));
  });

  it("says so when the endpoint can't be created", async () => {
    vi.spyOn(api, "externalSessions").mockResolvedValue([]);
    vi.spyOn(api, "externalMint").mockRejectedValue(new Error("boom"));
    render(<ExternalLlmCard />);
    fireEvent.click(screen.getByRole("button", { name: "Create endpoint" }));
    expect(await screen.findByText("Couldn't create the endpoint.")).toBeInTheDocument();
  });

  it("closes the endpoint screen and back to the card", async () => {
    vi.spyOn(api, "externalSessions").mockResolvedValue([ROW]);
    render(<ExternalLlmCard />);
    fireEvent.click(await screen.findByRole("button", { name: /Claude on the laptop/ }));
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.queryByRole("switch", { name: "Enabled" })).toBeNull();
    expect(screen.getByRole("heading", { name: "External LLM" })).toBeInTheDocument();
  });

  it("closes the endpoint screen on the phone's back gesture, leaving Settings open", async () => {
    vi.spyOn(api, "externalSessions").mockResolvedValue([ROW]);
    render(<ExternalLlmCard />);
    fireEvent.click(await screen.findByRole("button", { name: /Claude on the laptop/ }));
    act(() => {
      expect(closeTopModalLayer()).toBe(true);
    });
    expect(screen.queryByRole("switch", { name: "Enabled" })).toBeNull();
    expect(screen.getByRole("heading", { name: "External LLM" })).toBeInTheDocument();
  });

  it("builds the endpoint URL on the public origin, not the phone's private one", () => {
    setPublicOrigin("https://brain.example.com/");
    expect(externalEndpointUrl("ext-1")).toBe("https://brain.example.com/api/ext/llm/ext-1");
  });
});
