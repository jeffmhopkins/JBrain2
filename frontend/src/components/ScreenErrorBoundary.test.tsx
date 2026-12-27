import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ScreenErrorBoundary } from "./ScreenErrorBoundary";

let broken = true;
function Flaky() {
  if (broken) throw new Error("Invalid LatLng object: (null, null)");
  return <p>map</p>;
}

describe("ScreenErrorBoundary", () => {
  it("says a screen broke, in words, instead of drawing nothing, and retries", () => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => {});
    render(
      <ScreenErrorBoundary name="Location">
        <Flaky />
      </ScreenErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "The Location screen hit an error and couldn't open.",
    );
    expect(screen.getByText(/Invalid LatLng object/)).toBeInTheDocument();
    broken = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByText("map")).toBeInTheDocument();
    quiet.mockRestore();
  });
});
