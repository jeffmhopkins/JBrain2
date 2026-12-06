// Writes the fixture's bulk: MODULES small components, each pulling a few functions from
// date-fns and lodash-es, so `vite build` resolves and transforms hundreds of files the way
// a real app does. Generated at image build (deterministic) rather than committed, to keep
// the repo free of 300 near-identical files.
import { mkdirSync, writeFileSync } from "node:fs";

const MODULES = 300;
const dir = new URL("./src/generated/", import.meta.url);
mkdirSync(dir, { recursive: true });
const names = [];
for (let i = 0; i < MODULES; i++) {
  const name = `Mod${i}`;
  names.push(name);
  writeFileSync(
    new URL(`${name}.jsx`, dir),
    `import { addDays, format } from "date-fns";
import { chunk, sum } from "lodash-es";

export function ${name}({ seed }) {
  const day = format(addDays(new Date(2026, 0, 1), seed + ${i}), "yyyy-MM-dd");
  const total = sum(chunk([${i}, seed, ${i * 7}, 3], 2).map((c) => c.length));
  return <li>{"${name}"} {day} {total}</li>;
}
`,
  );
}
writeFileSync(
  new URL("index.js", dir),
  names.map((n) => `export { ${n} } from "./${n}.jsx";`).join("\n") +
    `\nimport * as all from "./index.js";\nexport const modules = Object.values(all).filter((v) => typeof v === "function");\n`,
);
