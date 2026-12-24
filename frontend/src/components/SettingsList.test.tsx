// The settings rows open in place: what has to hold is that only one category, and within
// it only one setting, is open at a time; that a closed category still says when something
// inside it is wrong now (amber is for that alone, never a caution about a choice); and that
// every row is a real button that says whether it is open.

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  SettingLine,
  SettingsCategory,
  SettingsSection,
  SettingsSub,
  useOpenOne,
} from "./SettingsList";

function Screen({ problem = null as string | null }) {
  const [open, toggle] = useOpenOne();
  return (
    <SettingsSection title="The assistant" sub="It all runs on the box.">
      <SettingsCategory
        title="Assistant"
        value="90 days"
        warnings={[null, problem]}
        open={open === "assistant"}
        onToggle={() => toggle("assistant")}
      >
        <SettingsSub title="Chats" />
        <SettingLine id="keep" title="Keep new chats" value="90 days" hint="Counted from the end.">
          <button type="button">90 days pick</button>
        </SettingLine>
        <SettingLine id="plans" title="Auto-approve plans" value="On" warn={problem}>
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

  it("shows its value, and a problem in force only while it is closed", () => {
    render(<Screen problem="The box couldn't save it." />);
    expect(row(/^Assistant/)).toHaveTextContent("90 days");
    expect(row(/^Assistant/)).toHaveTextContent("The box couldn't save it.");
    fireEvent.click(row(/^Assistant/));
    expect(row(/^Assistant/)).not.toHaveTextContent("The box couldn't save it.");
    // Open, the problem sits on the setting it is about.
    expect(row(/^Auto-approve plans/)).toHaveTextContent("The box couldn't save it.");
  });

  it("carries no warning line when nothing is wrong", () => {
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

describe("SettingsSection", () => {
  // "This phone" over a lone "This phone" category read twice (owner, 2026-12-24).
  it("leaves out the heading when it has no title", () => {
    render(
      <SettingsSection>
        <SettingLine id="theme" title="Theme" value="Dark" />
      </SettingsSection>,
    );
    expect(screen.queryByRole("heading")).toBeNull();
    expect(row(/^Theme/)).toBeInTheDocument();
  });
});
