import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal } from "../api/client";
import { LoginScreen } from "./LoginScreen";

const PRINCIPAL: Principal = {
  principal_id: "p1",
  kind: "owner_device",
  label: "Test device",
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("LoginScreen", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function fillAndSubmit(ownerKey: string) {
    fireEvent.change(screen.getByLabelText("Owner key"), {
      target: { value: ownerKey },
    });
    fireEvent.change(screen.getByLabelText("Device label"), {
      target: { value: "Test device" },
    });
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
  }

  it("submits the owner key and reports the principal on success", async () => {
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/auth/sign-in-here") return jsonResponse({ allowed: true, seen: "" });
      if (url === "/api/auth/session") return new Response(null, { status: 204 });
      if (url === "/api/auth/me") return jsonResponse(PRINCIPAL);
      throw new Error(`Unexpected fetch: ${url}`);
    });
    const onLogin = vi.fn();
    render(<LoginScreen onLogin={onLogin} />);
    await screen.findByLabelText("Owner key");

    fillAndSubmit("owner-key-123");

    await waitFor(() => expect(onLogin).toHaveBeenCalledWith(PRINCIPAL));
    const [, init] = fetchMock.mock.calls.find(
      ([input]) => String(input) === "/api/auth/session",
    ) ?? [undefined, undefined];
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("same-origin");
    expect(JSON.parse(String(init?.body))).toEqual({
      owner_key: "owner-key-123",
      device_label: "Test device",
    });
  });

  it("shows an error on a 401 and does not log in", async () => {
    fetchMock.mockImplementation(async (input) =>
      String(input) === "/api/auth/sign-in-here"
        ? jsonResponse({ allowed: true, seen: "" })
        : new Response(null, { status: 401 }),
    );
    const onLogin = vi.fn();
    render(<LoginScreen onLogin={onLogin} />);
    await screen.findByLabelText("Owner key");

    fillAndSubmit("wrong-key");

    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid owner key.");
    expect(onLogin).not.toHaveBeenCalled();
  });

  it("away from home, says to use the app instead of asking for the key", async () => {
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/auth/sign-in-here") return jsonResponse({ allowed: false });
      throw new Error(`Unexpected fetch: ${url}`);
    });
    render(<LoginScreen onLogin={vi.fn()} />);

    expect(
      await screen.findByText(/Away from home, use the JBrain app on your phone\./),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Owner key")).toBeNull();
  });

  it("at home, asks for the key", async () => {
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/auth/sign-in-here") return jsonResponse({ allowed: true });
      throw new Error(`Unexpected fetch: ${url}`);
    });
    render(<LoginScreen onLogin={vi.fn()} />);

    expect(await screen.findByLabelText("Owner key")).toBeInTheDocument();
    expect(screen.queryByText(/Sign-in works only at home/)).toBeNull();
  });

  it("a key the box refuses as away from home turns the form into the app pointer", async () => {
    let asked = 0;
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      // Home when the page opened, away by the time the key went in (the phone left the Wi-Fi).
      if (url === "/api/auth/sign-in-here")
        return jsonResponse({ allowed: asked++ === 0, seen: "198.51.100.4" });
      if (url === "/api/auth/session") return jsonResponse({ detail: "home only" }, 403);
      throw new Error(`Unexpected fetch: ${url}`);
    });
    const onLogin = vi.fn();
    render(<LoginScreen onLogin={onLogin} />);
    await screen.findByLabelText("Owner key");

    fillAndSubmit("owner-key-123");

    expect(await screen.findByText(/Sign-in works only at home\./)).toBeInTheDocument();
    expect(screen.getByText("The box saw this browser at 198.51.100.4.")).toBeInTheDocument();
    expect(onLogin).not.toHaveBeenCalled();
  });

  it("a 403 that isn't about where this is stays an error", async () => {
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/auth/sign-in-here") return jsonResponse({ allowed: true, seen: "" });
      if (url === "/api/auth/session") return jsonResponse({ detail: "cross-site" }, 403);
      throw new Error(`Unexpected fetch: ${url}`);
    });
    render(<LoginScreen onLogin={vi.fn()} />);
    await screen.findByLabelText("Owner key");

    fillAndSubmit("owner-key-123");

    expect(await screen.findByRole("alert")).toHaveTextContent("Login failed.");
    expect(screen.getByLabelText("Owner key")).toBeInTheDocument();
  });

  it("in the app, says to pair the phone again rather than to use the app", async () => {
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue("Mozilla/5.0 JBrainOwner/12");
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/auth/sign-in-here") return jsonResponse({ allowed: false, seen: "" });
      throw new Error(`Unexpected fetch: ${url}`);
    });
    render(<LoginScreen onLogin={vi.fn()} />);

    expect(await screen.findByText(/This phone isn't signed in\./)).toBeInTheDocument();
    expect(screen.queryByText(/use the JBrain app/)).toBeNull();
    expect(screen.queryByText(/The box saw/)).toBeNull();
  });

  it("when the box can't be reached, says so instead of asking for the key", async () => {
    let up = false;
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/auth/sign-in-here")
        return up ? jsonResponse({ allowed: true, seen: "" }) : new Response(null, { status: 502 });
      throw new Error(`Unexpected fetch: ${url}`);
    });
    render(<LoginScreen onLogin={vi.fn()} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Can't reach JBrain right now.");
    expect(screen.queryByLabelText("Owner key")).toBeNull();

    up = true;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByLabelText("Owner key")).toBeInTheDocument();
  });

  it("while it asks the box, shows no key field", () => {
    fetchMock.mockImplementation(() => new Promise<Response>(() => {}));
    render(<LoginScreen onLogin={vi.fn()} />);

    expect(screen.getByText("Checking the connection…")).toBeInTheDocument();
    expect(screen.queryByLabelText("Owner key")).toBeNull();
  });

  it("asks the box with a time limit, so a box that never answers turns into a retry", async () => {
    fetchMock.mockImplementation(() => new Promise<Response>(() => {}));
    render(<LoginScreen onLogin={vi.fn()} />);

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const [, init] = fetchMock.mock.calls[0] ?? [];
    expect(init?.signal).toBeInstanceOf(AbortSignal);
  });
});
