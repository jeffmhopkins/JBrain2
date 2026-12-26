// The photos mock dev shows for meals. An `<img src>` never goes through mockFetch, so the
// attachment route would 404 there: a picture taken this page load is kept as an object URL
// under the id the mock gave it, and a seeded meal draws a plate. Tiny on purpose, since the
// real client imports it; the fixtures themselves stay in the lazily loaded mockFood.ts.

const taken = new Map<string, string>();

export function keepMockFoodPhoto(id: string, url: string): void {
  taken.set(id, url);
}

// Placeholder image content, not theme styling: a plate with three portions.
const PLATES: Array<[string, string, string]> = [
  ["#8a4b3a", "#e0c25a", "#5f8f4a"],
  ["#c26b3c", "#7a5a3a", "#9c3a4a"],
  ["#d9b78a", "#a0522d", "#6b8e23"],
];

export function mockFoodPhotoUrl(id: string): string {
  const url = taken.get(id);
  if (url) return url;
  let h = 0;
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0;
  const [a, b, c] = PLATES[h % PLATES.length] ?? ["#8a4b3a", "#e0c25a", "#5f8f4a"];
  const svg = `<svg xmlns='http://www.w3.org/2000/svg' width='640' height='480'>
    <rect width='640' height='480' fill='#3b3a36'/>
    <circle cx='320' cy='240' r='210' fill='#e8ecee'/><circle cx='320' cy='240' r='170' fill='#f6f8f9'/>
    <ellipse cx='255' cy='205' rx='80' ry='58' fill='${a}'/>
    <ellipse cx='385' cy='215' rx='66' ry='50' fill='${b}'/>
    <ellipse cx='315' cy='315' rx='92' ry='44' fill='${c}'/></svg>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}
