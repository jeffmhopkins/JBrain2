import { useMemo, useState } from "react";
import { modules } from "./generated/index.js";

// Enough real work for the bundler (JSX, hooks, hundreds of generated modules importing
// two libraries) that the probe's build time measures a build rather than start-up.
export function App() {
  const [seed, setSeed] = useState(0);
  const [filter, setFilter] = useState("");
  const shown = useMemo(
    () => modules.filter((m) => m.name.includes(filter)),
    [filter],
  );
  return (
    <main>
      <h1>Probe fixture</h1>
      <button type="button" onClick={() => setSeed((s) => s + 1)}>
        seed {seed}
      </button>
      <input value={filter} onChange={(e) => setFilter(e.target.value)} />
      <ul>
        {shown.map((M) => (
          <M key={M.name} seed={seed} />
        ))}
      </ul>
    </main>
  );
}
