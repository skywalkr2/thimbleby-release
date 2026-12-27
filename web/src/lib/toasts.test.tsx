import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { wholeText } from "../test-utils";
import { ToastProvider, useToasts } from "./toasts";
import { type Undone } from "./undo-outcome";

function Pusher(props: { undo?: () => Promise<Undone> }) {
  const { push, undoLast } = useToasts();
  return (
    <>
      <button type="button" onClick={() => push({ message: `Message ${Math.random()}`, undo: props.undo })}>
        push
      </button>
      <button type="button" onClick={() => push({ message: "Fixed", action: { label: "Start", run: () => undefined } })}>
        fixed
      </button>
      <button type="button" onClick={() => push({ message: "Plain" })}>
        plain
      </button>
      <button type="button" onClick={undoLast}>
        undo last
      </button>
    </>
  );
}

test("an address in a message is one piece, so it goes to the next line whole and is never cut inside a word (S-2124)", async () => {
  const words = "Couldn't sign out of alex.studio@example.com. You are still signed in.";
  function Says() {
    const { push } = useToasts();
    return (
      <button type="button" onClick={() => push({ message: words, tone: "warn" })}>
        say
      </button>
    );
  }
  render(
    <ToastProvider seconds={0}>
      <Says />
    </ToastProvider>,
  );
  await userEvent.click(screen.getByRole("button", { name: "say" }));
  const message = await within(region()).findByText(wholeText(words));
  expect(message.querySelector("[data-address]")?.textContent).toBe("alex.studio@example.com.");
});

const region = () => screen.getByRole("region", { name: "Notifications" });

test("a toast shows in the notifications region, which announces politely, and can be dismissed", async () => {
  const user = userEvent.setup();
  render(
    <ToastProvider seconds={0}>
      <Pusher />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "fixed" }));
  expect(within(region()).getByText("Fixed")).toBeInTheDocument();
  expect(region().querySelector('[aria-live="polite"]')).not.toBeNull();
  expect(within(region()).getByRole("button", { name: "Start" })).toBeInTheDocument();
  await user.click(within(region()).getByRole("button", { name: "Dismiss" }));
  expect(within(region()).queryByText("Fixed")).toBeNull();
});

test("one toast shows at a time: the newest replaces the one before it, and it has an icon", async () => {
  const user = userEvent.setup();
  render(
    <ToastProvider seconds={0}>
      <Pusher />
    </ToastProvider>,
  );
  for (let i = 0; i < 5; i++) await user.click(screen.getByRole("button", { name: "push" }));
  expect(within(region()).getAllByRole("button", { name: "Dismiss" })).toHaveLength(1);
  expect(region().querySelector("[data-tone]")).not.toBeNull();
});

test("Undo runs the undo and says so, and the last undo is reachable by keyboard", async () => {
  const user = userEvent.setup();
  const undo = vi.fn(async (): Promise<Undone> => ({ undo: "done" }));
  render(
    <ToastProvider seconds={0}>
      <Pusher undo={undo} />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "push" }));
  await user.click(within(region()).getByRole("button", { name: "Undo" }));
  expect(undo).toHaveBeenCalledTimes(1);
  expect(await within(region()).findByText(/Undone/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "push" }));
  await user.click(screen.getByRole("button", { name: "undo last" }));
  await waitFor(() => expect(undo).toHaveBeenCalledTimes(2));
});

test("an Undo says Undone. when the undo reports it is done, not after the reads that follow it, and says nothing over a newer message", async () => {
  const user = userEvent.setup();
  let finishReads = () => {};
  const reads = new Promise<void>((resolve) => {
    finishReads = resolve;
  });
  const undo = vi.fn(async (confirmed: () => void) => {
    confirmed();
    await reads;
    return { undo: "done" as const };
  });
  function Slow() {
    const { push } = useToasts();
    return (
      <>
        <button type="button" onClick={() => push({ message: "Saved", undo })}>
          save
        </button>
        <button type="button" onClick={() => push({ message: "Next" })}>
          next
        </button>
      </>
    );
  }
  render(
    <ToastProvider seconds={0}>
      <Slow />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "save" }));
  await user.click(within(region()).getByRole("button", { name: "Undo" }));
  // The reads are still going; the toast already says it.
  expect(within(region()).getByText("Undone.")).toBeInTheDocument();
  // A message about the next thing done takes its place and is not replaced by a late "Undone.".
  await user.click(screen.getByRole("button", { name: "next" }));
  finishReads();
  await act(async () => {
    await reads;
  });
  expect(within(region()).getByText("Next")).toBeInTheDocument();
  expect(within(region()).queryByText(/Undone/)).toBeNull();
});

test("with nothing to undo, it says so", async () => {
  const user = userEvent.setup();
  render(
    <ToastProvider seconds={0}>
      <Pusher />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "undo last" }));
  expect(within(region()).getByText("Nothing to undo.")).toBeInTheDocument();
});

test("a toast goes by itself after its time, unless the pointer is on it", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  render(
    <ToastProvider seconds={2}>
      <Pusher />
    </ToastProvider>,
  );
  act(() => screen.getByRole("button", { name: "plain" }).click());
  expect(within(region()).getByText("Plain")).toBeInTheDocument();
  act(() => {
    vi.advanceTimersByTime(2100);
  });
  expect(within(region()).queryByText("Plain")).toBeNull();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("dismissAll takes every toast off the screen, and the page is told how many show while any do", async () => {
  const user = userEvent.setup();
  function Clearer() {
    const { dismissAll } = useToasts();
    return (
      <button type="button" onClick={dismissAll}>
        clear all
      </button>
    );
  }
  render(
    <ToastProvider seconds={0}>
      <Pusher />
      <Clearer />
    </ToastProvider>,
  );
  expect(document.documentElement).not.toHaveAttribute("data-toasts");
  await user.click(screen.getByRole("button", { name: "push" }));
  await user.click(screen.getByRole("button", { name: "push" }));
  expect(document.documentElement).toHaveAttribute("data-toasts");
  expect(document.documentElement.style.getPropertyValue("--toasts")).toBe("1");
  await user.click(screen.getByRole("button", { name: "clear all" }));
  expect(within(region()).queryAllByRole("button", { name: "Dismiss" })).toHaveLength(0);
  expect(document.documentElement).not.toHaveAttribute("data-toasts");
  expect(document.documentElement.style.getPropertyValue("--toasts")).toBe("");
});

function Same(props: { undo?: () => Promise<Undone>; many?: (n: number) => string }) {
  const { push } = useToasts();
  return (
    <button type="button" onClick={() => push({ message: "Reviewed and filed.", undo: props.undo, many: props.many })}>
      same
    </button>
  );
}

test("the same message pushed again is one toast with a count, and its Undo takes back the newest one", async () => {
  const user = userEvent.setup();
  const undo = vi.fn(async (): Promise<Undone> => ({ undo: "done" }));
  render(
    <ToastProvider seconds={0}>
      <Same undo={undo} many={(n) => `Filed ${n} reviews`} />
    </ToastProvider>,
  );
  for (let i = 0; i < 3; i++) await user.click(screen.getByRole("button", { name: "same" }));
  expect(within(region()).getAllByRole("button", { name: "Dismiss" })).toHaveLength(1);
  expect(within(region()).getByText("Filed 3 reviews")).toBeInTheDocument();
  await user.click(within(region()).getByRole("button", { name: "Undo last" }));
  expect(undo).toHaveBeenCalledTimes(1);
  // The note that it was undone replaces the toast; the two reviews still filed can be undone from the keyboard.
  expect(within(region()).getByText("Undone.")).toBeInTheDocument();
});

test("a repeated message without its own wording says how many times", async () => {
  const user = userEvent.setup();
  render(
    <ToastProvider seconds={0}>
      <Same />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "same" }));
  await user.click(screen.getByRole("button", { name: "same" }));
  expect(within(region()).getByText("Reviewed and filed. (2 times)")).toBeInTheDocument();
});

test("a toast with a button goes by itself after the longer time, a plain one after its own, and neither while the cursor is on it (S-2836)", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  render(
    <ToastProvider seconds={2} undoSeconds={5}>
      <Pusher />
    </ToastProvider>,
  );
  const pass = (ms: number) => act(() => void vi.advanceTimersByTime(ms));
  act(() => screen.getByRole("button", { name: "fixed" }).click());
  pass(4000);
  expect(within(region()).getByText("Fixed")).toBeInTheDocument();
  act(() => within(region()).getByRole("button", { name: "Start" }).focus());
  pass(60000);
  expect(within(region()).getByText("Fixed")).toBeInTheDocument();
  act(() => within(region()).getByRole("button", { name: "Start" }).blur());
  pass(6000);
  expect(within(region()).queryByText("Fixed")).toBeNull();
  act(() => screen.getByRole("button", { name: "plain" }).click());
  pass(3000);
  expect(within(region()).queryByText("Plain")).toBeNull();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("news that can wait shows after a message with a button has gone, and takes the place of its own earlier one at once (S-2836)", async () => {
  function News() {
    const { push } = useToasts();
    return (
      <>
        <button onClick={() => push({ message: "Reading", key: "one" })}>reading</button>
        <button onClick={() => push({ message: "Closed", undo: async () => ({ undo: "done" }) })}>close</button>
        <button onClick={() => push({ message: "Read", key: "one", waitsItsTurn: true, action: { label: "Open it", run: () => undefined } })}>read</button>
      </>
    );
  }
  const user = userEvent.setup();
  render(
    <ToastProvider seconds={0}>
      <News />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "reading" }));
  await user.click(screen.getByRole("button", { name: "read" }));
  expect(within(region()).queryByText("Reading")).toBeNull();
  expect(within(region()).getByText("Read")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "close" }));
  await user.click(screen.getByRole("button", { name: "read" }));
  expect(within(region()).getByText("Closed")).toBeInTheDocument();
  expect(within(region()).queryByText("Read")).toBeNull();
  await user.click(within(region()).getByRole("button", { name: "Dismiss" }));
  expect(await within(region()).findByText("Read")).toBeInTheDocument();
});

test("news that waited never takes the place of Undone.: it shows after the Undo has said what it came to", async () => {
  let finish: (came: Undone) => void = () => undefined;
  function News() {
    const { push } = useToasts();
    const news = { waitsItsTurn: true, action: { label: "Open it", run: () => undefined } };
    return (
      <>
        <button onClick={() => push({ message: "Closed", undo: () => new Promise<Undone>((done) => (finish = done)) })}>close</button>
        <button onClick={() => push({ message: "Read", key: "one", ...news })}>read</button>
        <button onClick={() => push({ message: "Read the other", key: "two", ...news })}>read another</button>
      </>
    );
  }
  const user = userEvent.setup();
  render(
    <ToastProvider seconds={0}>
      <News />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "close" }));
  await user.click(screen.getByRole("button", { name: "read" }));
  await user.click(within(region()).getByRole("button", { name: "Undo" }));
  // News that comes while the Undo runs waits as well.
  await user.click(screen.getByRole("button", { name: "read another" }));
  expect(within(region()).queryByText(/^Read/)).toBeNull();
  await act(async () => finish({ undo: "done" }));
  expect(within(region()).getByText("Undone.")).toBeInTheDocument();
  await user.click(within(region()).getByRole("button", { name: "Dismiss" }));
  expect(await within(region()).findByText("Read")).toBeInTheDocument();
  await user.click(within(region()).getByRole("button", { name: "Dismiss" }));
  expect(await within(region()).findByText("Read the other")).toBeInTheDocument();
});

function undoToast(undoSeconds: number) {
  vi.useFakeTimers();
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  render(
    <ToastProvider seconds={2} undoSeconds={undoSeconds}>
      <Pusher undo={async () => ({ undo: "done" })} />
    </ToastProvider>,
  );
  act(() => screen.getByRole("button", { name: "push" }).click());
}

const shown = () => within(region()).queryByRole("button", { name: "Undo" });

test("a toast with Undo goes after the Undo time, which is its own and longer than a note's", () => {
  undoToast(5);
  act(() => {
    vi.advanceTimersByTime(4000);
  });
  expect(shown()).toBeInTheDocument();
  act(() => {
    vi.advanceTimersByTime(1200);
  });
  expect(shown()).toBeNull();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("a toast with Undo waits while the pointer or the cursor is on it, then goes after the time again", () => {
  undoToast(5);
  const toast = region().querySelector("[data-toast]") as HTMLElement;
  act(() => {
    fireEvent.mouseEnter(toast);
  });
  act(() => {
    vi.advanceTimersByTime(60000);
  });
  expect(shown()).toBeInTheDocument();
  act(() => {
    within(region()).getByRole("button", { name: "Undo" }).focus();
    fireEvent.mouseLeave(toast);
  });
  act(() => {
    vi.advanceTimersByTime(60000);
  });
  expect(shown()).toBeInTheDocument();
  act(() => {
    within(region()).getByRole("button", { name: "Undo" }).blur();
  });
  act(() => {
    vi.advanceTimersByTime(5200);
  });
  expect(shown()).toBeNull();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("a toast with Undo is kept until it is closed when the Undo time is 0", () => {
  undoToast(0);
  act(() => {
    vi.advanceTimersByTime(600000);
  });
  expect(shown()).toBeInTheDocument();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("toasts that stay do not pile up: a newer one replaces the one showing", async () => {
  vi.useFakeTimers();
  render(
    <ToastProvider seconds={2}>
      <Pusher undo={async () => ({ undo: "done" })} />
    </ToastProvider>,
  );
  for (let i = 0; i < 5; i++) act(() => screen.getByRole("button", { name: "push" }).click());
  act(() => {
    vi.advanceTimersByTime(60000);
  });
  expect(within(region()).getAllByRole("button", { name: "Undo" })).toHaveLength(1);
  vi.useRealTimers();
});

test("reduced motion does not keep a toast longer: it goes after its time like any other", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: () => undefined, removeEventListener: () => undefined }));
  render(
    <ToastProvider seconds={2}>
      <Pusher />
    </ToastProvider>,
  );
  act(() => screen.getByRole("button", { name: "plain" }).click());
  act(() => {
    vi.advanceTimersByTime(2100);
  });
  expect(within(region()).queryByText("Plain")).toBeNull();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("a toast waits while the pointer or the cursor is on it, and goes once both have left", async () => {
  vi.useFakeTimers();
  render(
    <ToastProvider seconds={2}>
      <Pusher />
    </ToastProvider>,
  );
  act(() => screen.getByRole("button", { name: "plain" }).click());
  const toast = within(region()).getByText("Plain").parentElement!;
  act(() => {
    toast.dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
  });
  act(() => {
    vi.advanceTimersByTime(5000);
  });
  expect(within(region()).getByText("Plain")).toBeInTheDocument();
  act(() => {
    toast.dispatchEvent(new MouseEvent("mouseout", { bubbles: true }));
  });
  act(() => {
    vi.advanceTimersByTime(2100);
  });
  expect(within(region()).queryByText("Plain")).toBeNull();
  vi.useRealTimers();
});

test("F6 moves the cursor to the newest toast, and Escape puts it away and gives the cursor back", async () => {
  const user = userEvent.setup();
  render(
    <ToastProvider seconds={0}>
      <Pusher />
    </ToastProvider>,
  );
  const opener = screen.getByRole("button", { name: "fixed" });
  await user.click(opener);
  opener.focus();
  await user.keyboard("{F6}");
  expect(region().contains(document.activeElement)).toBe(true);
  await user.keyboard("{Escape}");
  expect(within(region()).queryByText("Fixed")).toBeNull();
  expect(opener).toHaveFocus();
});

test("a newer toast with the same key replaces the one showing, and that one's Undo goes with it", async () => {
  const first = vi.fn(async (): Promise<Undone> => ({ undo: "done" }));
  const second = vi.fn(async (): Promise<Undone> => ({ undo: "done" }));
  function Push() {
    const { push, undoLast } = useToasts();
    return (
      <>
        <button type="button" onClick={() => push({ key: "thing", message: "Drafted it", undo: first })}>one</button>
        <button type="button" onClick={() => push({ key: "thing", message: "Sent it", undo: second })}>two</button>
        <button type="button" onClick={undoLast}>last</button>
      </>
    );
  }
  render(
    <ToastProvider seconds={0}>
      <Push />
    </ToastProvider>,
  );
  await userEvent.click(screen.getByRole("button", { name: "one" }));
  await userEvent.click(screen.getByRole("button", { name: "two" }));
  expect(within(region()).queryByText("Drafted it")).toBeNull();
  expect(within(region()).getAllByRole("button", { name: "Undo" })).toHaveLength(1);
  await userEvent.click(screen.getByRole("button", { name: "last" }));
  expect(second).toHaveBeenCalledTimes(1);
  expect(first).not.toHaveBeenCalled();
});

test("an Undo that says what it did itself is not followed by the general word, which would replace it", async () => {
  const user = userEvent.setup();
  function Says() {
    const { push } = useToasts();
    return (
      <button type="button" onClick={() => push({ message: "Sent", undo: async () => (push({ message: "Took back the change to your mail." }), { undo: "done" }) })}>
        say
      </button>
    );
  }
  render(
    <ToastProvider seconds={0}>
      <Says />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "say" }));
  await user.click(within(region()).getByRole("button", { name: "Undo" }));
  expect(await within(region()).findByText("Took back the change to your mail.")).toBeInTheDocument();
  expect(within(region()).queryByText("Undone.")).toBeNull();
});

test("an Undo that fails without saying so shows a warning", async () => {
  const user = userEvent.setup();
  function Fails() {
    const { push } = useToasts();
    return (
      <button type="button" onClick={() => push({ message: "Sent", undo: () => Promise.reject(new Error("no")) })}>
        fail
      </button>
    );
  }
  render(
    <ToastProvider seconds={0}>
      <Fails />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "fail" }));
  await user.click(within(region()).getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(region().querySelector('[data-tone="warn"]')).not.toBeNull());
});

function Notice() {
  const { push } = useToasts();
  return (
    <>
      <button type="button" onClick={() => push({ message: "Saved the name.", undo: async () => ({ undo: "done" }) })}>
        save
      </button>
      <button type="button" onClick={() => push({ message: "A notice of the app's own.", action: { label: "Act", run: () => undefined }, yields: true })}>
        notice
      </button>
    </>
  );
}

test("a notice of the app's own never takes the place of the message about what the person just did", async () => {
  const user = userEvent.setup();
  render(
    <ToastProvider seconds={0}>
      <Notice />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "save" }));
  await user.click(screen.getByRole("button", { name: "notice" }));
  expect(region()).toHaveTextContent("Saved the name.");
  expect(within(region()).getByRole("button", { name: "Undo" })).toBeInTheDocument();
  expect(region()).not.toHaveTextContent("A notice of the app's own.");
  await user.click(within(region()).getByRole("button", { name: "Dismiss" }));
  await user.click(screen.getByRole("button", { name: "notice" }));
  expect(region()).toHaveTextContent("A notice of the app's own.");
});

function NoticeDuringUndo() {
  const { push } = useToasts();
  const notice = () => push({ message: "A notice of the app's own.", action: { label: "Act", run: () => undefined }, yields: true });
  return (
    <button type="button" onClick={() => push({ message: "Saved the name.", undo: async () => (notice(), { undo: "done" }) })}>
      save
    </button>
  );
}

test("a notice of the app's own that arrives while an Undo runs doesn't stand in for saying it was undone", async () => {
  const user = userEvent.setup();
  render(
    <ToastProvider seconds={0}>
      <NoticeDuringUndo />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "save" }));
  await user.click(within(region()).getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(region()).toHaveTextContent("Undone."));
});

test("moving to another screen clears a note that offers nothing to do or only Undo (Undo stays on the keyboard), and keeps one with an action, and one shown as the person arrives", async () => {
  const user = userEvent.setup();
  const start = Date.now();
  const clock = vi.spyOn(Date, "now").mockReturnValue(start);
  const undo = vi.fn(async (): Promise<Undone> => ({ undo: "done" }));
  render(
    <ToastProvider seconds={0}>
      <Pusher undo={undo} />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "plain" }));
  expect(within(region()).getByText("Plain")).toBeInTheDocument();
  clock.mockReturnValue(start + 400);
  await act(async () => {
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  expect(within(region()).queryByText("Plain")).toBeNull();
  // One with only Undo is gone after the move; the keyboard's undo-last still reaches it.
  await user.click(screen.getByRole("button", { name: "push" }));
  expect(within(region()).getByText(/^Message /)).toBeInTheDocument();
  clock.mockReturnValue(start + 5000);
  await act(async () => {
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  expect(within(region()).queryByText(/^Message /)).toBeNull();
  await user.click(screen.getByRole("button", { name: "undo last" }));
  await waitFor(() => expect(undo).toHaveBeenCalledTimes(1));
  // A note pushed in the moment of the move is about that move, so it stays.
  await user.click(screen.getByRole("button", { name: "plain" }));
  await act(async () => {
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  expect(within(region()).getByText("Plain")).toBeInTheDocument();
  clock.mockRestore();
});

test("a note whose own act opens another page stays through that move, however late the page opens, and goes with the next", async () => {
  const start = Date.now();
  const clock = vi.spyOn(Date, "now").mockReturnValue(start);
  function Joins() {
    const { push } = useToasts();
    return <button onClick={() => push({ message: "One entry now", opens: true, undo: async () => ({ undo: "done" }) })}>join</button>;
  }
  render(
    <ToastProvider seconds={0}>
      <Joins />
    </ToastProvider>,
  );
  await userEvent.setup().click(screen.getByRole("button", { name: "join" }));
  const move = (later: number) => {
    clock.mockReturnValue(start + later);
    act(() => void window.dispatchEvent(new HashChangeEvent("hashchange")));
  };
  move(4000);
  expect(within(region()).getByText("One entry now")).toBeInTheDocument();
  expect(within(region()).getByRole("button", { name: "Undo" })).toBeInTheDocument();
  move(5000);
  expect(within(region()).queryByText("One entry now")).toBeNull();
  clock.mockRestore();
});

// A failure shown with a check reads as success: every toast that says something did not work or was blocked draws the warning tone.
test("every toast that reports a failure or a block names the warning tone", async () => {
  const { readdirSync, readFileSync } = await import("node:fs");
  const { join } = await import("node:path");
  const root = join(__dirname, "..");
  const files: string[] = [];
  const walk = (dir: string) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const path = join(dir, entry.name);
      if (entry.isDirectory()) walk(path);
      else if (/\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name)) files.push(path);
    }
  };
  walk(root);
  const missing: string[] = [];
  for (const file of files) {
    readFileSync(file, "utf8")
      .split("\n")
      .forEach((line, i) => {
        if (/push\(\{ message: t\(["'`A-Za-z_.? :=-]*(blocked|not_kept|_failed|couldnt)/.test(line) && !/tone: /.test(line)) missing.push(`${file.slice(root.length)}:${i + 1}`);
      });
  }
  expect(missing, "a failure toast without the warning tone").toEqual([]);
});
