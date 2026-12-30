// The box's label for a helper's research shown off its chat (the library, a share page): the
// hosts it cited and when, from the snapshot, never words the model wrote.
import type { ResearchLabel } from "../api/client";

export function researchLabel(r: ResearchLabel): string {
  const at = new Date(r.at).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
  const head = r.stopped ? "Research (helper stopped)" : "Research";
  return [head, ...r.hosts, at].join(" · ");
}
