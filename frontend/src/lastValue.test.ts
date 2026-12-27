import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import {
  MAX_AGE_MS,
  clearLastValues,
  readLastValue,
  setLastValueOwner,
  useLastValue,
  writeLastValue,
} from "./lastValue";

afterEach(() => {
  setLastValueOwner(null);
  localStorage.clear();
});

describe("lastValue", () => {
  it("keeps nothing before anyone is signed in", () => {
    writeLastValue("ops.metrics", { n: 1 });

    expect(localStorage.length).toBe(0);
    expect(readLastValue("ops.metrics")).toBeNull();
  });

  it("hands back what was kept, with when", () => {
    setLastValueOwner("p1");
    writeLastValue("ops.metrics", { n: 1 }, 1000);

    expect(readLastValue("ops.metrics", 2000)).toEqual({ value: { n: 1 }, at: 1000 });
  });

  it("drops a copy too old to mean 'the last value'", () => {
    setLastValueOwner("p1");
    writeLastValue("ops.metrics", { n: 1 }, 0);

    expect(readLastValue("ops.metrics", MAX_AGE_MS + 1)).toBeNull();
    expect(localStorage.length).toBe(0);
  });

  it("drops a copy written for an older shape", () => {
    setLastValueOwner("p1");
    localStorage.setItem(
      "jbrain.last:p1:ops.metrics",
      JSON.stringify({ v: 0, at: Date.now(), value: {} }),
    );

    expect(readLastValue("ops.metrics")).toBeNull();
  });

  it("ignores a copy that is not valid JSON", () => {
    setLastValueOwner("p1");
    localStorage.setItem("jbrain.last:p1:ops.metrics", "{");

    expect(readLastValue("ops.metrics")).toBeNull();
  });

  it("never shows one principal's copy to another, and drops it when they sign in", () => {
    setLastValueOwner("p1");
    writeLastValue("ops.metrics", { n: 1 });
    localStorage.setItem("unrelated", "kept");

    setLastValueOwner("p2");

    expect(readLastValue("ops.metrics")).toBeNull();
    expect(localStorage.getItem("unrelated")).toBe("kept");
    expect(localStorage.length).toBe(1);
  });

  it("clears every kept copy at sign-out, and nothing else", () => {
    setLastValueOwner("p1");
    writeLastValue("ops.metrics", { n: 1 });
    localStorage.setItem("unrelated", "kept");

    clearLastValues();

    expect(readLastValue("ops.metrics")).toBeNull();
    expect(localStorage.getItem("unrelated")).toBe("kept");
  });

  it("keeps nothing a read still in flight at sign-out writes back", () => {
    setLastValueOwner("p1");
    clearLastValues();

    writeLastValue("ops.metrics", { n: 1 });

    expect(localStorage.length).toBe(0);
  });

  it("writes only what the screen's trim keeps, and shows the whole value", () => {
    setLastValueOwner("p1");
    type V = { n: number; secret?: string };
    const trim = (v: V): V => ({ n: v.n });
    const { result } = renderHook(() => useLastValue<V>("ops.metrics", trim));

    act(() => result.current[1]({ n: 3, secret: "s" }));

    expect(result.current[0]).toEqual({ n: 3, secret: "s" });
    expect(readLastValue("ops.metrics")?.value).toEqual({ n: 3 });
  });

  it("clears again when the app sees the sign-out land", () => {
    setLastValueOwner("p1");
    writeLastValue("ops.metrics", { n: 1 });

    setLastValueOwner(null);
    setLastValueOwner("p1");

    expect(readLastValue("ops.metrics")).toBeNull();
  });

  it("drops a copy stamped ahead of this device's clock", () => {
    setLastValueOwner("p1");
    writeLastValue("ops.metrics", { n: 1 }, 5000);

    expect(readLastValue("ops.metrics", 1000)).toBeNull();
  });

  it("hands back the same setter on every render when no trim is given", () => {
    setLastValueOwner("p1");
    const { result, rerender } = renderHook(() => useLastValue("ops.metrics"));
    const first = result.current[1];

    rerender();

    expect(result.current[1]).toBe(first);
  });

  it("opens the hook on the copy, then marks a fresh value as not kept", () => {
    setLastValueOwner("p1");
    writeLastValue("ops.metrics", { n: 1 }, Date.now() - 5000);

    const { result } = renderHook(() => useLastValue<{ n: number }>("ops.metrics"));
    expect(result.current[0]).toEqual({ n: 1 });
    expect(result.current[2]).not.toBeNull();

    act(() => result.current[1]({ n: 2 }));

    expect(result.current[0]).toEqual({ n: 2 });
    expect(result.current[2]).toBeNull();
    expect(readLastValue("ops.metrics")?.value).toEqual({ n: 2 });
  });

  it("takes an updater, and handing back the copy keeps its age", () => {
    setLastValueOwner("p1");
    const at = Date.now() - 1000;
    writeLastValue("ops.metrics", [1], at);
    const { result } = renderHook(() => useLastValue<number[]>("ops.metrics"));

    act(() => result.current[1]((prev) => prev ?? []));
    expect(result.current[2]).toBe(at);
    expect(readLastValue("ops.metrics")?.at).toBe(at);

    act(() => result.current[1]((prev) => [...(prev ?? []), 2]));
    expect(result.current[0]).toEqual([1, 2]);
    expect(result.current[2]).toBeNull();
  });

  it("opens empty with nothing kept", () => {
    setLastValueOwner("p1");

    const { result } = renderHook(() => useLastValue("ops.metrics"));

    expect(result.current[0]).toBeNull();
    expect(result.current[2]).toBeNull();
  });
});
