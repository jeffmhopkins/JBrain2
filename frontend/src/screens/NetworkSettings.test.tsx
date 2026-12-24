import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { publicOrigin, setPublicOrigin } from "../publicOrigin";
import { NetworkLines, shareHost, useNetwork } from "./NetworkSettings";

// What has to hold: both home-network saves send what was typed and show the box's own words
// on a 403 (where the owner is) or a 422 (the value), the saved address becomes the origin
// links leave with, and the certificate is a same-origin download.

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

interface Opts {
  urlStatus?: number;
  subnetStatus?: number;
}

function fakeBox(opts: Opts = {}) {
  const calls: { method: string; path: string; body?: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method, path, body });
      if (path === "/api/owner-devices/enroll/subnet") {
        if (method === "PUT") {
          if (opts.subnetStatus === 403) return json({ detail: "The box saw 172.18.0.1." }, 403);
          if (opts.subnetStatus === 422) return json({ detail: "not a subnet" }, 422);
          return json({ subnet: body.subnet });
        }
        return json({ subnet: "192.168.1.0/24" });
      }
      if (path === "/api/owner-devices/public-url") {
        if (method === "PUT") {
          if (opts.urlStatus === 403) return json({ detail: "The box saw 172.18.0.1." }, 403);
          return json({ url: body.url, env_url: "" });
        }
        return json({ url: "", env_url: "https://env.example.net" });
      }
      return json({ detail: "unexpected" }, 500);
    }),
  );
  return { calls };
}

function Network() {
  return <NetworkLines n={useNetwork()} />;
}

function row(title: string): HTMLElement {
  const names = [...document.querySelectorAll(".sl-name")].filter((n) => n.textContent === title);
  if (names.length !== 1) throw new Error(`${names.length} lines titled ${title}`);
  return names[0]?.closest("button") as HTMLElement;
}

afterEach(() => {
  vi.unstubAllGlobals();
  setPublicOrigin(null);
});

describe("Server settings → Network", () => {
  it("offers the box's certificate as a same-origin download", () => {
    fakeBox();
    render(<Network />);
    fireEvent.click(row("Box certificate"));
    const link = screen.getByRole("link", { name: "Download the box's certificate" });
    expect(link).toHaveAttribute("href", "/api/lan/root.crt");
    expect(link).toHaveAttribute("download", "jbrain-box-root.crt");
  });

  it("shows the address links leave with on the closed line, and names the setup one", async () => {
    fakeBox();
    render(<Network />);
    await waitFor(() => expect(row("Links you share")).toHaveTextContent("env.example.net"));
    fireEvent.click(row("Links you share"));
    expect(
      screen.getByText("Using https://env.example.net from the box's setup."),
    ).toBeInTheDocument();
  });

  it("saves the public address and updates the link origin", async () => {
    const { calls } = fakeBox();
    render(<Network />);
    fireEvent.click(row("Links you share"));
    const input = screen.getByLabelText("Public address");
    fireEvent.change(input, { target: { value: "https://brain.example.com" } });
    const line = input.closest(".sl-line") as HTMLElement;
    fireEvent.click(within(line).getByRole("button", { name: "Save" }));
    expect(await within(line).findByText("Saved.")).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "PUT",
      path: "/api/owner-devices/public-url",
      body: { url: "https://brain.example.com" },
    });
    expect(publicOrigin()).toBe("https://brain.example.com");
  });

  it("shows the box's reason when the public address is changed from elsewhere", async () => {
    fakeBox({ urlStatus: 403 });
    render(<Network />);
    fireEvent.click(row("Links you share"));
    const line = screen.getByLabelText("Public address").closest(".sl-line") as HTMLElement;
    fireEvent.click(within(line).getByRole("button", { name: "Save" }));
    expect(await within(line).findByText("The box saw 172.18.0.1.")).toBeInTheDocument();
    expect(publicOrigin()).toBe(window.location.origin);
  });

  it("saves the home subnet, and shows a 403 and a 422 in its words", async () => {
    const ok = fakeBox();
    const { unmount } = render(<Network />);
    fireEvent.click(row("Home network"));
    let input = screen.getByLabelText("Home subnet");
    await waitFor(() => expect(input).toHaveValue("192.168.1.0/24"));
    fireEvent.change(input, { target: { value: "10.0.0.0/8" } });
    let line = input.closest(".sl-line") as HTMLElement;
    fireEvent.click(within(line).getByRole("button", { name: "Save" }));
    expect(await within(line).findByText("Saved.")).toBeInTheDocument();
    expect(ok.calls).toContainEqual({
      method: "PUT",
      path: "/api/owner-devices/enroll/subnet",
      body: { subnet: "10.0.0.0/8" },
    });
    unmount();

    for (const [status, words] of [
      [403, "The box saw 172.18.0.1."],
      [422, "not a subnet"],
    ] as const) {
      fakeBox({ subnetStatus: status });
      const again = render(<Network />);
      fireEvent.click(row("Home network"));
      input = screen.getByLabelText("Home subnet");
      line = input.closest(".sl-line") as HTMLElement;
      fireEvent.click(within(line).getByRole("button", { name: "Save" }));
      expect(await within(line).findByText(words)).toBeInTheDocument();
      again.unmount();
    }
  });
});

describe("shareHost", () => {
  it("reads the host from the saved address, else the setup one", () => {
    expect(shareHost(null)).toBe("");
    expect(shareHost({ url: "", env_url: "" })).toBe("Not set");
    expect(shareHost({ url: "https://a.example/x", env_url: "https://b.example" })).toBe(
      "a.example",
    );
    expect(shareHost({ url: "", env_url: "https://b.example" })).toBe("b.example");
  });
});
