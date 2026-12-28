import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type MedicalRefSource, api } from "../api/client";
import { MedicalRefsLines, medicalRefsSummary, useMedicalRefs } from "./MedicalRefsSettings";

function source(over: Partial<MedicalRefSource>): MedicalRefSource {
  return {
    id: "rxnorm",
    title: "RxNorm (prescribable drugs)",
    license: "Public, no license needed (NLM)",
    size_bytes: 75153777,
    state: "idle",
    bytes_done: 0,
    bytes_total: 0,
    rows: 0,
    release: "",
    error: "",
    finished_at: null,
    ...over,
  };
}

const MP = source({
  id: "medlineplus",
  title: "MedlinePlus health topics",
  license: "Public domain, courtesy of MedlinePlus (NLM)",
  size_bytes: 4820866,
});

function Lines() {
  const m = useMedicalRefs();
  return (
    <>
      <span data-testid="summary">{medicalRefsSummary(m)}</span>
      <MedicalRefsLines m={m} />
    </>
  );
}

describe("Medicines & conditions settings", () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("downloads a table and follows it until it is on the box", async () => {
    vi.spyOn(api, "medicalRefs")
      .mockResolvedValueOnce([source({}), MP])
      .mockResolvedValue([source({ state: "ready", rows: 33250, release: "2026-12-07" }), MP]);
    const install = vi
      .spyOn(api, "medicalInstallRef")
      .mockResolvedValue([source({ state: "downloading", bytes_done: 30, bytes_total: 100 }), MP]);
    render(<Lines />);

    expect(await screen.findByText("Not downloaded")).toBeTruthy();
    expect(screen.getByText("Public domain, courtesy of MedlinePlus (NLM)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Download 75 MB" }));
    expect(install).toHaveBeenCalledWith("rxnorm");
    expect(await screen.findByText("Downloading… 30%")).toBeTruthy();
    expect(screen.getByTestId("summary").textContent).toBe("Downloading…");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(await screen.findByText("33,250 drugs · 2026-12-07")).toBeTruthy();
    expect(screen.getByTestId("summary").textContent).toBe("1 of 2 on the box");
    expect(screen.getByRole("button", { name: "Update" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Download 5 MB" })).toBeTruthy();
  });

  it("removes a table behind a second tap", async () => {
    const ready = source({ state: "ready", rows: 33250 });
    const mp = { ...MP, state: "ready" as const, rows: 1017 };
    vi.spyOn(api, "medicalRefs")
      .mockResolvedValueOnce([ready, mp])
      .mockResolvedValue([source({}), mp]);
    const remove = vi.spyOn(api, "medicalRemoveRef").mockResolvedValue();
    render(<Lines />);
    expect((await screen.findByTestId("summary")).textContent).toBe("On the box");
    const removes = await screen.findAllByRole("button", { name: "Remove" });
    fireEvent.click(removes[0] as HTMLElement);
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to remove" }));
    expect(remove).toHaveBeenCalledWith("rxnorm");
    expect(await screen.findByText("1,017 topics")).toBeTruthy();
  });

  it("says so when the box can't be read, and an older box shows nothing", async () => {
    vi.spyOn(api, "medicalRefs").mockRejectedValueOnce(new Error("503"));
    render(<Lines />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    vi.spyOn(api, "medicalRefs").mockResolvedValue({} as unknown as MedicalRefSource[]);
    const { result } = renderHook(() => useMedicalRefs());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(result.current.sources).toBeNull();
    expect(medicalRefsSummary(result.current)).toBe("");
  });
});
