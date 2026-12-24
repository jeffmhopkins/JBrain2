// The settings rows open in place: what has to hold is that only one category, and within
// it only one setting, is open at a time; that a closed category still says when a risky
// choice inside it is on; and that every row is a real button that says whether it is open.

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  SettingLine,
  SettingsCategory,
  SettingsSection,
  SettingsSub,
  useOpenOne,
} from "./SettingsList";

function Screen({ planWarn = null as string | null }) {
  const [open, toggle] = useOpenOne();
  return (
    <SettingsSection title="The assistant" sub="It all runs on the box.">
      <SettingsCategory
        title="Assistant"
        value="90 days"
        warnings={[null, planWarn]}
        open={open === "assistant"}
        onToggle={() => toggle("assistant")}
      >
        <SettingsSub title="Chats" />
        <SettingLine id="keep" title="Keep new chats" value="90 days" hint="Counted from the end.">
          <button type="button">90 days pick</button>
        </SettingLine>
        <SettingLine id="plans" title="Auto-approve plans" value="On" warn={planWarn}>
          <button type="button">On pick</button>
        </SettingLine>
      </SettingsCategory>
      <SettingsCategory
        title="Web search"
        value="SearXNG"
        open={open === "web"}
        onToggle={() => toggle("web")}
      >
        <SettingLine id="searx" title="SearXNG" value="On the box" />
      </SettingsCategory>
    </SettingsSection>
  );
}

const row = (name: RegExp) => screen.getByRole("button", { name });

describe("SettingsCategory", () => {
  it("opens in place to its settings, and a tap closes it again", () => {
    render(<Screen />);
    expect(row(/^Assistant/)).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("button", { name: /^Keep new chats/ })).toBeNull();
    fireEvent.click(row(/^Assistant/));
    expect(row(/^Assistant/)).toHaveAttribute("aria-expanded", "true");
    expect(row(/^Keep new chats/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Chats" })).toBeInTheDocument();
    fireEvent.click(row(/^Assistant/));
    expect(screen.queryByRole("button", { name: /^Keep new chats/ })).toBeNull();
  });

  it("keeps one category open at a time", () => {
    render(<Screen />);
    fireEvent.click(row(/^Assistant/));
    fireEvent.click(row(/^Web search/));
    expect(row(/^Assistant/)).toHaveAttribute("aria-expanded", "false");
    expect(row(/^Web search/)).toHaveAttribute("aria-expanded", "true");
    expect(screen.queryByRole("button", { name: /^Keep new chats/ })).toBeNull();
    expect(row(/^SearXNG/)).toBeInTheDocument();
  });

  it("shows its value, and a warning in force only while it is closed", () => {
    render(<Screen planWarn="A web page could start work." />);
    expect(row(/^Assistant/)).toHaveTextContent("90 days");
    expect(row(/^Assistant/)).toHaveTextContent("A web page could start work.");
    fireEvent.click(row(/^Assistant/));
    expect(row(/^Assistant/)).not.toHaveTextContent("A web page could start work.");
    // Open, the warning sits on the setting it is about.
    expect(row(/^Auto-approve plans/)).toHaveTextContent("A web page could start work.");
  });

  it("carries no warning line when nothing risky is on", () => {
    const { container } = render(<Screen />);
    expect(container.querySelector(".sl-warn")).toBeNull();
  });
});

describe("SettingLine", () => {
  it("opens in place to its controls and hint, one at a time", () => {
    render(<Screen />);
    fireEvent.click(row(/^Assistant/));
    fireEvent.click(row(/^Keep new chats/));
    expect(row(/^Keep new chats/)).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "90 days pick" })).toBeInTheDocument();
    expect(screen.getByText("Counted from the end.")).toBeInTheDocument();
    fireEvent.click(row(/^Auto-approve plans/));
    expect(screen.queryByRole("button", { name: "90 days pick" })).toBeNull();
    expect(screen.getByRole("button", { name: "On pick" })).toBeInTheDocument();
    fireEvent.click(row(/^Auto-approve plans/));
    expect(screen.queryByRole("button", { name: "On pick" })).toBeNull();
  });

  it("forgets which line was open when its category closes", () => {
    render(<Screen />);
    fireEvent.click(row(/^Assistant/));
    fireEvent.click(row(/^Keep new chats/));
    fireEvent.click(row(/^Assistant/));
    fireEvent.click(row(/^Assistant/));
    expect(row(/^Keep new chats/)).toHaveAttribute("aria-expanded", "false");
  });

  it("opens on its own outside a category", () => {
    render(
      <>
        <SettingLine id="a" title="One">
          <span>one body</span>
        </SettingLine>
        <SettingLine id="b" title="Two">
          <span>two body</span>
        </SettingLine>
      </>,
    );
    fireEvent.click(row(/^One/));
    fireEvent.click(row(/^Two/));
    expect(screen.getByText("one body")).toBeInTheDocument();
    expect(screen.getByText("two body")).toBeInTheDocument();
  });

  it("points its button at the body it opened", () => {
    render(<Screen />);
    fireEvent.click(row(/^Assistant/));
    fireEvent.click(row(/^Keep new chats/));
    const id = row(/^Keep new chats/).getAttribute("aria-controls");
    expect(id).toBeTruthy();
    expect(document.getElementById(id ?? "")).toContainElement(
      screen.getByRole("button", { name: "90 days pick" }),
    );
  });
});
