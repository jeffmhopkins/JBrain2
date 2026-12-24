import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CameraSetting } from "../api/client";
import { CameraLines, camerasSummary, useCameras } from "./CameraSettings";

function Cameras() {
  const c = useCameras();
  return (
    <>
      <p>{camerasSummary(c.cameras)}</p>
      <CameraLines c={c} />
    </>
  );
}

const line = (name: RegExp) => screen.getByRole("button", { name });

// What has to hold: the list never shows a password, an edit that leaves the password blank
// sends none (so the box keeps it), a 422 from the box is shown in its words, Remove takes two
// taps, and Test shows the camera's still or its error.

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const PORCH: CameraSetting = {
  id: "c1",
  name: "Porch",
  host: "192.168.1.40",
  user: "root",
  has_password: true,
};

interface Opts {
  cameras?: CameraSetting[];
  putStatus?: number;
  test?: unknown;
}

function fakeBox(opts: Opts = {}) {
  const state = { cameras: opts.cameras ?? [PORCH] };
  const calls: { method: string; path: string; body?: unknown }[] = [];
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path, body });
    if (path === "/api/settings/cameras" && method === "GET") return json(state);
    if (path === "/api/settings/cameras" && method === "PUT") {
      if (opts.putStatus === 422) return json({ detail: "a camera's address must be its IP" }, 422);
      if (opts.putStatus) return json({ detail: "boom" }, opts.putStatus);
      const sent = body.cameras as {
        id?: string;
        name: string;
        host: string;
        user: string;
        password?: string;
      }[];
      state.cameras = sent.map((c, i) => ({
        id: c.id ?? `new${i}`,
        name: c.name,
        host: c.host,
        user: c.user,
        has_password: Boolean(c.password) || Boolean(c.id),
      }));
      return json(state);
    }
    if (path === "/api/settings/cameras/test") {
      return json(
        opts.test ?? {
          ok: true,
          detail: "Got a still and the position (pan 50%, tilt 50%).",
          image: "data:image/jpeg;base64,AAAA",
          pan_pct: 50,
          tilt_pct: 50,
        },
      );
    }
    return json({ detail: "unexpected" }, 500);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { state, calls };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Device settings → Cameras", () => {
  it("lists the saved cameras without a password", async () => {
    fakeBox();
    render(<Cameras />);
    const row = await screen.findByRole("button", { name: /^Porch/ });
    expect(row).toHaveTextContent("192.168.1.40");
    expect(screen.getByText("1 set up")).toBeInTheDocument();
    expect(screen.queryByText(/no password/)).toBeNull();
    // The password field opens with the line, and is never filled in.
    fireEvent.click(row);
    expect(screen.getByLabelText("Password")).toHaveValue("");
  });

  it("says none are set up and adds one with its password", async () => {
    const { calls } = fakeBox({ cameras: [] });
    render(<Cameras />);
    expect(await screen.findByText("None")).toBeInTheDocument();
    fireEvent.click(line(/^Add a camera/));
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: " Garage " } });
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "10.0.0.9" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(save);
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: "PUT",
        path: "/api/settings/cameras",
        body: { cameras: [{ name: "Garage", host: "10.0.0.9", user: "root", password: "pw" }] },
      }),
    );
    expect(await screen.findByRole("button", { name: /^Garage/ })).toBeInTheDocument();
    // The Add form starts over blank for the next one.
    expect(screen.getByLabelText("Name")).toHaveValue("");
  });

  it("an edit with a blank password sends none, so the saved one is kept", async () => {
    const { calls } = fakeBox();
    render(<Cameras />);
    fireEvent.click(await screen.findByRole("button", { name: /^Porch/ }));
    expect(screen.getByLabelText("Password")).toHaveAttribute("placeholder", "•••••• (saved)");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Front porch" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: "PUT",
        path: "/api/settings/cameras",
        body: {
          cameras: [{ id: "c1", name: "Front porch", host: "192.168.1.40", user: "root" }],
        },
      }),
    );
  });

  it("shows the box's words when a save is refused", async () => {
    fakeBox({ cameras: [], putStatus: 422 });
    render(<Cameras />);
    await screen.findByText("None");
    fireEvent.click(line(/^Add a camera/));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Out" } });
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "8.8.8.8" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("a camera's address must be its IP")).toBeInTheDocument();
  });

  it("says a save failed for any other reason", async () => {
    fakeBox({ putStatus: 500 });
    render(<Cameras />);
    fireEvent.click(await screen.findByRole("button", { name: /^Porch/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove Porch?" }));
    expect(await screen.findByText("Could not save.")).toBeInTheDocument();
  });

  it("removes a camera on the second tap", async () => {
    const { calls } = fakeBox();
    render(<Cameras />);
    fireEvent.click(await screen.findByRole("button", { name: /^Porch/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Remove Porch?" }));
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: "PUT",
        path: "/api/settings/cameras",
        body: { cameras: [] },
      }),
    );
    expect(await screen.findByText("None")).toBeInTheDocument();
  });

  it("Test shows what the camera sees", async () => {
    const { calls } = fakeBox();
    render(<Cameras />);
    fireEvent.click(await screen.findByRole("button", { name: /^Porch/ }));
    fireEvent.click(screen.getByRole("button", { name: "Test" }));
    const still = await screen.findByRole("img", { name: "What the camera sees" });
    expect(still).toHaveAttribute("src", "data:image/jpeg;base64,AAAA");
    expect(screen.getByText(/pan 50%, tilt 50%/)).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "POST",
      path: "/api/settings/cameras/test",
      body: { id: "c1", name: "Porch", host: "192.168.1.40", user: "root" },
    });
  });

  it("Test shows a camera's error with no still", async () => {
    fakeBox({
      test: {
        ok: false,
        detail: "No still: the camera refused the user name or password.",
        image: null,
        pan_pct: null,
        tilt_pct: null,
      },
    });
    render(<Cameras />);
    await screen.findByText("1 set up");
    fireEvent.click(line(/^Add a camera/));
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "192.168.1.50" } });
    fireEvent.click(screen.getByRole("button", { name: "Test" }));
    const error = await screen.findByText(/refused the user name or password/);
    expect(error).toHaveClass("settings-error");
    expect(screen.queryByRole("img")).toBeNull();
    // Folding the line away is how an add is abandoned.
    fireEvent.click(line(/^Add a camera/));
    expect(screen.queryByLabelText("Address")).toBeNull();
  });
});
