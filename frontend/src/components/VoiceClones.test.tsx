import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type VoiceClone, api } from "../api/client";
import type { LineTick, StartLine } from "../voiceLine";
import { AddVoiceSheet, CLONE_SCRIPT, DESIGN_HINT, VoiceCloneList } from "./VoiceClones";

const ID = "0b7e1f4a-3c2d-4e5f-8a9b-1c2d3e4f5a6b";

function clone(over: Partial<VoiceClone> = {}): VoiceClone {
  return {
    id: ID,
    name: "Dad",
    transcript: "The morning was quiet.",
    seconds: 14,
    created_at: "2026-12-30T12:00:00Z",
    voice: `qwen3-clone-${ID}`,
    voice_npu: `qwen3-npu-clone-${ID}`,
    ...over,
  };
}

function fakeMic() {
  const mic = { tick: null as LineTick | null, live: 0, heard: 0 };
  const start: StartLine = async (onTick) => {
    mic.tick = onTick;
    mic.live += 1;
    return {
      stop: () => {
        mic.live -= 1;
        return { wav: new Blob(["RIFF take"], { type: "audio/wav" }), speech: mic.heard };
      },
      cancel: () => {
        mic.live -= 1;
      },
    };
  };
  const speak = (secs: number) =>
    act(() => {
      mic.heard = secs;
      mic.tick?.(0.6, secs);
    });
  return { mic, start, speak };
}

beforeEach(() => {
  vi.spyOn(api, "transcribeVoiceClone").mockResolvedValue("The morning was quiet, so I made tea.");
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("AddVoiceSheet", () => {
  it("records the script, fills in what the box heard, and saves it named", async () => {
    const { mic, start, speak } = fakeMic();
    const add = vi.spyOn(api, "addVoiceClone").mockResolvedValue(clone({ name: "Me" }));
    const onSaved = vi.fn();
    render(<AddVoiceSheet record={start} onClose={() => {}} onSaved={onSaved} />);
    expect(screen.getByText(CLONE_SCRIPT)).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Save voice" });
    expect(save).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Start recording" }));
    await waitFor(() => expect(mic.live).toBe(1));
    speak(12);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(mic.live).toBe(0);

    const heard = (await screen.findByLabelText("What it heard")) as HTMLTextAreaElement;
    await waitFor(() => expect(heard.value).toBe("The morning was quiet, so I made tea."));
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("Me");
    fireEvent.change(heard, { target: { value: "The morning was quiet." } });
    fireEvent.click(screen.getByRole("button", { name: "Save voice" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const [name, words, audio] = add.mock.calls[0] ?? [];
    expect(name).toBe("Me");
    expect(words).toBe("The morning was quiet.");
    expect(atob(audio ?? "")).toBe("RIFF take");
  });

  it("asks again when too little speech came through, and keeps nothing", async () => {
    const { start, speak } = fakeMic();
    render(<AddVoiceSheet record={start} onClose={() => {}} onSaved={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Start recording" }));
    await screen.findByRole("button", { name: "Stop" });
    speak(1.2);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Only 1.2 s of speech");
    expect(screen.queryByLabelText("What it heard")).toBeNull();
    expect(screen.getByRole("button", { name: "Save voice" })).toBeDisabled();
  });

  it("starts one recorder however fast the mic is tapped", async () => {
    const { mic, start } = fakeMic();
    let grant: () => void = () => {};
    const slow: StartLine = (...args) =>
      new Promise((r) => {
        grant = () => r(start(...args));
      });
    render(<AddVoiceSheet record={slow} onClose={() => {}} onSaved={() => {}} />);
    const btn = screen.getByRole("button", { name: "Start recording" });
    fireEvent.click(btn);
    fireEvent.click(btn);
    await act(async () => grant());
    await waitFor(() => expect(mic.live).toBe(1));
    await screen.findByRole("button", { name: "Stop" });
    expect(mic.live).toBe(1);
  });

  it("turns the mic off when the sheet closes mid-take", async () => {
    const { mic, start } = fakeMic();
    const { unmount } = render(
      <AddVoiceSheet record={start} onClose={() => {}} onSaved={() => {}} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Start recording" }));
    await waitFor(() => expect(mic.live).toBe(1));
    unmount();
    expect(mic.live).toBe(0);
  });

  it("takes an uploaded clip, named for its file, and refuses one too short", async () => {
    const readFile = vi
      .fn()
      .mockResolvedValueOnce({ wav: new Blob(["short"]), seconds: 1.5 })
      .mockResolvedValueOnce({ wav: new Blob(["RIFF tape"]), seconds: 9 });
    render(<AddVoiceSheet readFile={readFile} onClose={() => {}} onSaved={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Upload a clip" }));
    const input = screen.getByLabelText("Audio file");
    fireEvent.change(input, { target: { files: [new File(["x"], "tiny.m4a")] } });
    expect(await screen.findByRole("alert")).toHaveTextContent("1.5 s");
    fireEvent.change(input, { target: { files: [new File(["x"], "grandpa-tape.m4a")] } });
    expect(await screen.findByLabelText("What it heard")).toBeInTheDocument();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("grandpa-tape");
  });

  it("says why the box refused it", async () => {
    const { start, speak } = fakeMic();
    vi.spyOn(api, "addVoiceClone").mockRejectedValue(new Error("the recording is cut short"));
    render(<AddVoiceSheet record={start} onClose={() => {}} onSaved={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Start recording" }));
    await screen.findByRole("button", { name: "Stop" });
    speak(8);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Save voice" })).not.toBeDisabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Save voice" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("cut short");
  });
});

describe("AddVoiceSheet · Describe", () => {
  const SAID = "Hello there. I'll be reading your answers aloud from now on.";

  it("is offered only when the box has the voice designer", () => {
    const { unmount } = render(<AddVoiceSheet onClose={() => {}} onSaved={() => {}} />);
    expect(screen.queryByRole("button", { name: "Describe" })).toBeNull();
    unmount();
    render(<AddVoiceSheet canDescribe onClose={() => {}} onSaved={() => {}} />);
    expect(screen.getByRole("button", { name: "Describe" })).toBeInTheDocument();
  });

  it("makes a sample from the description, plays it, and saves it with its words", async () => {
    const revoke = vi.fn();
    vi.stubGlobal("URL", { ...URL, createObjectURL: () => "blob:x", revokeObjectURL: revoke });
    const play = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal(
      "Audio",
      vi.fn(() => ({ play, pause: () => {} })),
    );
    const design = vi
      .fn()
      .mockResolvedValue({ audio: btoa("RIFF old"), seconds: 14, transcript: SAID });
    const add = vi.spyOn(api, "addVoiceClone").mockResolvedValue(clone({ name: "Grandpa" }));
    const onSaved = vi.fn();
    const { unmount } = render(
      <AddVoiceSheet canDescribe design={design} onClose={() => {}} onSaved={onSaved} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Describe" }));
    const box = screen.getByLabelText("What should it sound like?") as HTMLTextAreaElement;
    expect(box.placeholder).toBe(DESIGN_HINT);
    expect(screen.getByRole("button", { name: "Make a sample" })).toBeDisabled();
    fireEvent.change(box, { target: { value: " an old man, deep and slow " } });
    fireEvent.click(screen.getByRole("button", { name: "Make a sample" }));
    expect(design).toHaveBeenCalledWith("an old man, deep and slow");
    fireEvent.click(await screen.findByRole("button", { name: "Play sample" }));
    expect(play).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    expect(screen.queryByLabelText("What it heard")).toBeNull();
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Grandpa" } });
    fireEvent.click(screen.getByRole("button", { name: "Save voice" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const [name, words, audio] = add.mock.calls[0] ?? [];
    expect(name).toBe("Grandpa");
    expect(words).toBe(SAID);
    expect(atob(audio ?? "")).toBe("RIFF old");
    unmount();
    expect(revoke).toHaveBeenCalledWith("blob:x");
  });

  it("writes a random description, or grows the owner's words into one", async () => {
    const describe = vi
      .fn()
      .mockResolvedValueOnce("A cheerful old fisherman, low and gravelly, slow and warm.")
      .mockResolvedValueOnce("An old sailor in his seventies with a deep, weathered voice.");
    render(<AddVoiceSheet canDescribe describe={describe} onClose={() => {}} onSaved={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Describe" }));
    const box = screen.getByLabelText("What should it sound like?") as HTMLTextAreaElement;
    expect(screen.getByRole("button", { name: "Expand" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Surprise me" }));
    expect(describe).toHaveBeenLastCalledWith("");
    await waitFor(() => expect(box.value).toContain("fisherman"));
    fireEvent.change(box, { target: { value: " old sailor " } });
    fireEvent.click(screen.getByRole("button", { name: "Expand" }));
    expect(describe).toHaveBeenLastCalledWith("old sailor");
    await waitFor(() => expect(box.value).toContain("weathered"));
  });

  it("says why the box couldn't write a description", async () => {
    const describe = vi.fn().mockRejectedValue(new Error("Couldn't think of a voice right now."));
    render(<AddVoiceSheet canDescribe describe={describe} onClose={() => {}} onSaved={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Describe" }));
    fireEvent.click(screen.getByRole("button", { name: "Surprise me" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("couldn't write one");
    expect(screen.getByRole("button", { name: "Surprise me" })).not.toBeDisabled();
  });

  it("says why the box couldn't make the voice, and keeps nothing to save", async () => {
    const design = vi.fn().mockRejectedValue(new Error("the voice designer is not running"));
    render(<AddVoiceSheet canDescribe design={design} onClose={() => {}} onSaved={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Describe" }));
    fireEvent.change(screen.getByLabelText("What should it sound like?"), {
      target: { value: "an old man" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Make a sample" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("not running");
    expect(screen.getByRole("button", { name: "Save voice" })).toBeDisabled();
  });
});

describe("VoiceCloneList", () => {
  it("lists each voice, uses one, renames one and deletes one in two taps", async () => {
    vi.spyOn(api, "voiceClones").mockResolvedValue([
      clone(),
      clone({ id: "b", name: "Grandpa", voice: "qwen3-clone-b", voice_npu: "qwen3-npu-clone-b" }),
    ]);
    const rename = vi.spyOn(api, "updateVoiceClone").mockResolvedValue(clone({ name: "Pop" }));
    const del = vi.spyOn(api, "deleteVoiceClone").mockResolvedValue();
    const onUse = vi.fn();
    const onChanged = vi.fn();
    const onCurrentDeleted = vi.fn();
    render(
      <VoiceCloneList
        current={`qwen3-npu-clone-${ID}`}
        onUse={onUse}
        onChanged={onChanged}
        onCurrentDeleted={onCurrentDeleted}
      />,
    );
    const list = within(await screen.findByRole("group", { name: "Your voices" }));
    expect(list.getByText("0:14 clip · reading aloud now")).toBeInTheDocument();
    // The voice in use has no Use; the other does.
    expect(list.getAllByRole("button", { name: "Use" })).toHaveLength(1);
    fireEvent.click(list.getByRole("button", { name: "Use" }));
    expect(onUse.mock.calls[0]?.[0].name).toBe("Grandpa");

    fireEvent.click(list.getAllByRole("button", { name: "Rename" })[0] as HTMLElement);
    const name = (await screen.findByLabelText("Name")) as HTMLInputElement;
    fireEvent.change(name, { target: { value: "Pop" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(rename).toHaveBeenCalledWith(ID, {
        name: "Pop",
        transcript: "The morning was quiet.",
      }),
    );
    expect(await list.findByText("Pop")).toBeInTheDocument();

    fireEvent.click(list.getByRole("button", { name: "Delete Grandpa" }));
    fireEvent.click(list.getByRole("button", { name: "Delete Grandpa" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("b"));
    await waitFor(() => expect(list.queryByText("Grandpa")).toBeNull());
    expect(onChanged).toHaveBeenCalledTimes(2);
    expect(onCurrentDeleted).not.toHaveBeenCalled();

    // Deleting the voice read-aloud uses moves read-aloud off it.
    fireEvent.click(list.getByRole("button", { name: "Delete Pop" }));
    fireEvent.click(list.getByRole("button", { name: "Delete Pop" }));
    await waitFor(() => expect(onCurrentDeleted).toHaveBeenCalledTimes(1));
  });

  it("plays nothing when Stop comes before the recording does", async () => {
    vi.spyOn(api, "voiceClones").mockResolvedValue([clone()]);
    let land: (b: Blob) => void = () => {};
    vi.spyOn(api, "voiceCloneAudio").mockReturnValue(
      new Promise<Blob>((r) => {
        land = r;
      }),
    );
    const made = vi.fn();
    vi.stubGlobal(
      "Audio",
      class {
        constructor() {
          made();
        }
        play() {
          return Promise.resolve();
        }
        pause() {}
      },
    );
    render(
      <VoiceCloneList
        current={null}
        onUse={() => {}}
        onChanged={() => {}}
        onCurrentDeleted={() => {}}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Play Dad" }));
    fireEvent.click(screen.getByRole("button", { name: "Stop Dad" }));
    await act(async () => land(new Blob(["RIFF"])));
    expect(made).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Play Dad" })).toBeInTheDocument();
  });

  it("says there are none yet, and Add a voice opens the sheet", async () => {
    vi.spyOn(api, "voiceClones").mockResolvedValue([]);
    render(
      <VoiceCloneList
        current={null}
        onUse={() => {}}
        onChanged={() => {}}
        onCurrentDeleted={() => {}}
      />,
    );
    expect(await screen.findByText(/No voices yet/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Add a voice/ }));
    expect(await screen.findByText(CLONE_SCRIPT)).toBeInTheDocument();
  });
});
