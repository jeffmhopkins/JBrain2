import { render } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useNotificationLinks } from "./notificationLinks";

// App's wiring in small: the open callback through a ref, and the sign-in state as a prop.
function Harness({
  signedIn,
  open,
}: { signedIn: boolean; open: (k: string, r: string) => boolean }) {
  const ref = useRef(open);
  ref.current = open;
  useNotificationLinks(signedIn, ref);
  return null;
}

function at(search: string) {
  window.history.replaceState(null, "", `/${search}`);
}

afterEach(() => {
  at("");
  window.__jbrainNotification = undefined;
});

describe("notification links", () => {
  it("opens a cold-start link once signed in, and takes it off the address", () => {
    at("?notify=camera_motion&ref=0b6c1f0e-2a4d-4f7e-9c11-3d5e7a9b1c2d");
    const open = vi.fn(() => true);
    render(<Harness signedIn open={open} />);
    expect(open).toHaveBeenCalledWith("camera_motion", "0b6c1f0e-2a4d-4f7e-9c11-3d5e7a9b1c2d");
    expect(window.location.search).toBe("");
  });

  it("waits for the sign-in, keeping the link on the address until then", () => {
    at("?notify=camera_motion&ref=e1");
    const open = vi.fn(() => true);
    const { rerender } = render(<Harness signedIn={false} open={open} />);
    expect(open).not.toHaveBeenCalled();
    expect(window.__jbrainNotification).toBeUndefined();
    expect(window.location.search).toBe("?notify=camera_motion&ref=e1");
    rerender(<Harness signedIn open={open} />);
    expect(open).toHaveBeenCalledWith("camera_motion", "e1");
    expect(window.location.search).toBe("");
  });

  it("leaves an address it doesn't open alone", () => {
    at("?notify=camera_motion&ref=..%2Fsettings");
    const open = vi.fn(() => true);
    render(<Harness signedIn open={open} />);
    expect(open).not.toHaveBeenCalled();
    expect(window.location.search).toBe("?notify=camera_motion&ref=..%2Fsettings");
    at("?notify=reminder&ref=r1");
    render(<Harness signedIn open={open} />);
    expect(window.location.search).toBe("?notify=reminder&ref=r1");
  });

  it("installs the host's hook while signed in and takes it away after", () => {
    const open = vi.fn(() => true);
    const { rerender, unmount } = render(<Harness signedIn open={open} />);
    expect(window.__jbrainNotification?.("camera_alert", "s1")).toBe(true);
    expect(open).toHaveBeenCalledWith("camera_alert", "s1");
    rerender(<Harness signedIn={false} open={open} />);
    expect(window.__jbrainNotification).toBeUndefined();
    rerender(<Harness signedIn open={open} />);
    expect(window.__jbrainNotification).toBeTypeOf("function");
    unmount();
    expect(window.__jbrainNotification).toBeUndefined();
  });
});
