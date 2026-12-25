// The controls inside an opened settings line (Controls.dc.html). What has to hold: a plain
// on/off is one tap on a real switch that opens nothing; a list's trash only arms its row, and
// anything but the second tap (Cancel, a tap elsewhere, Escape) disarms it; the add row is the
// list's last row and opens its form; a destructive button takes two taps and forgets the first
// when the owner taps away; a read-only value is no button at all.

import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import {
  AddForm,
  AddRow,
  ChoiceList,
  ConfirmButton,
  ItemList,
  ItemRow,
  SettingSlider,
  SettingSwitch,
  SettingValue,
} from "./SettingsControls";

describe("SettingSwitch", () => {
  function Harness({ start = false as boolean | null, onChange = vi.fn() }) {
    const [on, setOn] = useState<boolean | null>(start);
    return (
      <SettingSwitch
        title="Read answers out loud"
        sub="On this phone only."
        checked={on}
        onChange={(next) => {
          onChange(next);
          setOn(next);
        }}
      />
    );
  }

  it("is a named switch on the row that flips in one tap and opens nothing", () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    const sw = screen.getByRole("switch", { name: "Read answers out loud" });
    expect(sw).toHaveAttribute("aria-checked", "false");
    expect(sw).toHaveAccessibleDescription("On this phone only.");
    expect(sw).not.toHaveAttribute("aria-expanded");
    fireEvent.click(sw);
    expect(onChange).toHaveBeenCalledWith(true);
    expect(sw).toHaveAttribute("aria-checked", "true");
    fireEvent.click(sw);
    expect(onChange).toHaveBeenLastCalledWith(false);
  });

  it("shows no state it doesn't know, and can't be flipped until it does", () => {
    const onChange = vi.fn();
    render(<Harness start={null} onChange={onChange} />);
    const sw = screen.getByRole("switch", { name: "Read answers out loud" });
    expect(sw).toBeDisabled();
    fireEvent.click(sw);
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe("SettingValue", () => {
  it("reads with no chevron and is no button", () => {
    render(<SettingValue title="Time zone" value="Europe/Lisbon" />);
    expect(screen.getByText("Europe/Lisbon")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    expect(document.querySelector(".sl-chev")).toBeNull();
  });
});

describe("SettingSlider", () => {
  it("shows its value beside its name and commits on release", () => {
    const onInput = vi.fn();
    const onCommit = vi.fn();
    render(
      <SettingSlider
        label="Speed"
        display="1.10×"
        value={1.1}
        min={0.5}
        max={2}
        step={0.05}
        onInput={onInput}
        onCommit={onCommit}
      />,
    );
    const slider = screen.getByRole("slider", { name: "Speed" });
    expect(screen.getByText("1.10×")).toHaveClass("sl-slider-v");
    fireEvent.change(slider, { target: { value: "1.5" } });
    expect(onInput).toHaveBeenCalledWith(1.5);
    fireEvent.pointerUp(slider);
    expect(onCommit).toHaveBeenCalledOnce();
  });
});

describe("ChoiceList", () => {
  it("lists five or more choices as radios with the picked one checked", () => {
    const onPick = vi.fn();
    render(
      <ChoiceList
        label="Keep new chats"
        value="90"
        onPick={onPick}
        options={["forever", "365", "90", "30", "7"].map((k) => ({ key: k, label: k }))}
      />,
    );
    const group = within(screen.getByRole("group", { name: "Keep new chats" }));
    expect(group.getAllByRole("radio")).toHaveLength(5);
    expect(group.getByRole("radio", { name: "90" })).toBeChecked();
    fireEvent.click(group.getByRole("radio", { name: "7" }));
    expect(onPick).toHaveBeenCalledWith("7");
  });
});

describe("ItemList with item actions", () => {
  function Words({ onRemove = vi.fn(), onTest = vi.fn() }) {
    const [adding, setAdding] = useState(false);
    return (
      <>
        <ItemList label="Pronunciations">
          {["Kokoro", "GrowBot"].map((w) => (
            <ItemRow
              key={w}
              name={w}
              sub="spelling"
              action={{ icon: "play", label: `Test ${w}`, onClick: () => onTest(w) }}
              remove={{ onRemove: () => onRemove(w), note: "Gone for good." }}
            />
          ))}
          {adding ? (
            <AddForm>
              <label>
                Word
                <input />
              </label>
            </AddForm>
          ) : (
            <AddRow label="Add a pronunciation" onClick={() => setAdding(true)} />
          )}
        </ItemList>
        <button type="button">Elsewhere</button>
      </>
    );
  }

  it("runs the main action from its small play button", () => {
    const onTest = vi.fn();
    render(<Words onTest={onTest} />);
    fireEvent.click(screen.getByRole("button", { name: "Test Kokoro" }));
    expect(onTest).toHaveBeenCalledWith("Kokoro");
  });

  it("arms a row on the first tap of its trash and deletes on the second", () => {
    const onRemove = vi.fn();
    render(<Words onRemove={onRemove} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete GrowBot" }));
    expect(onRemove).not.toHaveBeenCalled();
    const row = screen.getByText("GrowBot").closest(".sl-irow") as HTMLElement;
    expect(row).toHaveClass("armed");
    expect(within(row).getByText("Gone for good.")).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    // Armed, the row offers no play: only Cancel and the confirm.
    expect(within(row).queryByRole("button", { name: "Test GrowBot" })).toBeNull();
    // The other rows are untouched.
    expect(screen.getByText("Kokoro").closest(".sl-irow")).not.toHaveClass("armed");
    fireEvent.click(within(row).getByRole("button", { name: "Delete GrowBot" }));
    expect(onRemove).toHaveBeenCalledWith("GrowBot");
    expect(row).not.toHaveClass("armed");
  });

  it("disarms on Cancel, on a tap elsewhere and on Escape", () => {
    const onRemove = vi.fn();
    render(<Words onRemove={onRemove} />);
    const row = () => screen.getByText("GrowBot").closest(".sl-irow") as HTMLElement;

    fireEvent.click(screen.getByRole("button", { name: "Delete GrowBot" }));
    fireEvent.click(within(row()).getByRole("button", { name: "Cancel" }));
    expect(row()).not.toHaveClass("armed");

    fireEvent.click(screen.getByRole("button", { name: "Delete GrowBot" }));
    fireEvent.pointerDown(screen.getByRole("button", { name: "Elsewhere" }));
    expect(row()).not.toHaveClass("armed");

    fireEvent.click(screen.getByRole("button", { name: "Delete GrowBot" }));
    fireEvent.keyDown(document, { key: "Escape" });
    expect(row()).not.toHaveClass("armed");

    // Disarmed, the trash arms again rather than deleting.
    fireEvent.click(screen.getByRole("button", { name: "Delete GrowBot" }));
    expect(onRemove).not.toHaveBeenCalled();
  });

  // Disarming unmounts the confirm that held focus; a keyboard user lands back on the trash, not
  // the page body. A tap elsewhere already chose where focus goes, so it's left there.
  it("returns focus to the trash on Escape and Cancel, but not on a tap elsewhere", () => {
    render(<Words />);
    const trash = () => screen.getByRole("button", { name: "Delete GrowBot" });
    const row = () => screen.getByText("GrowBot").closest(".sl-irow") as HTMLElement;

    fireEvent.click(trash());
    expect(within(row()).getByRole("button", { name: "Delete GrowBot" })).toHaveFocus();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(trash()).toHaveFocus();

    fireEvent.click(trash());
    fireEvent.click(within(row()).getByRole("button", { name: "Cancel" }));
    expect(trash()).toHaveFocus();

    fireEvent.click(trash());
    fireEvent.pointerDown(screen.getByRole("button", { name: "Elsewhere" }));
    expect(row()).not.toHaveClass("armed");
    expect(trash()).not.toHaveFocus();
  });

  it("names the armed button apart from the trash when asked", () => {
    const onArm = vi.fn();
    render(
      <ItemList label="Phones">
        <ItemRow
          name="Pixel"
          remove={{
            label: "Revoke Pixel",
            confirm: "Revoke",
            confirmLabel: "Confirm revoke Pixel",
            onArm,
            onRemove: () => {},
          }}
        />
      </ItemList>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Revoke Pixel" }));
    expect(onArm).toHaveBeenCalledOnce();
    expect(screen.queryByRole("button", { name: "Revoke Pixel" })).toBeNull();
    expect(screen.getByRole("button", { name: "Confirm revoke Pixel" })).toHaveTextContent(
      "Revoke",
    );
  });

  it("ends the list with an add row that opens its form in place", () => {
    render(<Words />);
    const list = screen.getByRole("group", { name: "Pronunciations" });
    const add = within(list).getByRole("button", { name: "Add a pronunciation" });
    expect(list.lastElementChild).toBe(add);
    fireEvent.click(add);
    expect(within(list).queryByRole("button", { name: "Add a pronunciation" })).toBeNull();
    expect(within(list).getByLabelText("Word")).toBeInTheDocument();
  });
});

describe("ConfirmButton", () => {
  function Harness({ onConfirm }: { onConfirm: () => void }) {
    return (
      <>
        <ConfirmButton confirmLabel="Tap again to log out" onConfirm={onConfirm}>
          Log out
        </ConfirmButton>
        <button type="button">Elsewhere</button>
      </>
    );
  }

  it("only arms on the first tap, and acts on the second", () => {
    const onConfirm = vi.fn();
    render(<Harness onConfirm={onConfirm} />);
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to log out" }));
    expect(onConfirm).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "Log out" })).toBeInTheDocument();
  });

  it("disarms when the owner taps away, even where a tap focuses nothing", () => {
    const onConfirm = vi.fn();
    render(<Harness onConfirm={onConfirm} />);
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    fireEvent.blur(screen.getByRole("button", { name: "Tap again to log out" }));
    expect(screen.getByRole("button", { name: "Log out" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    fireEvent.pointerDown(screen.getByRole("button", { name: "Elsewhere" }));
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(onConfirm).not.toHaveBeenCalled();
  });
});
