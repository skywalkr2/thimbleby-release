import "@testing-library/jest-dom/vitest";
import { act, cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { useBackCloses } from "./back-closes";

// A pane or drawer is a function of `open`; each test opens some, then moves and goes Back the way the browser does.
function Open(props: { open: boolean; onClose: () => boolean | void }) {
  useBackCloses(props.open, props.onClose);
  return null;
}

const settle = () => act(() => new Promise<void>((done) => window.setTimeout(done, 30)));
const back = async () => {
  await act(async () => {
    window.history.back();
    await new Promise<void>((done) => window.setTimeout(done, 30));
  });
};
/** A link to another address: a new entry, and the pop event that browsers send for a fragment move. */
const follow = async (hash: string) => {
  await act(async () => {
    window.location.hash = hash;
    await new Promise<void>((done) => window.setTimeout(done, 30));
  });
};

afterEach(() => {
  cleanup();
  window.location.hash = "";
});

test("a link to another address is not Back: what is open stays open, Back closes it and stays on the new screen, Back again goes to the screen before", async () => {
  window.location.hash = "#before";
  const close = vi.fn();
  render(<Open open onClose={close} />);
  await settle();
  await follow("#people");
  expect(close).not.toHaveBeenCalled();
  await back();
  await waitFor(() => expect(close).toHaveBeenCalledTimes(1));
  expect(window.location.hash).toBe("#people");
  await back();
  expect(window.location.hash).toBe("#before");
  expect(close).toHaveBeenCalledTimes(1);
});

test("Back with nothing moved closes it once and stays on the screen", async () => {
  window.location.hash = "#before";
  const close = vi.fn();
  render(<Open open onClose={close} />);
  await settle();
  await back();
  await waitFor(() => expect(close).toHaveBeenCalledTimes(1));
  expect(window.location.hash).toBe("#before");
});

test("two open at once close from the top, one for each Back, before and after a move", async () => {
  window.location.hash = "#before";
  const lower = vi.fn();
  const upper = vi.fn();
  render(
    <>
      <Open open onClose={lower} />
      <Open open onClose={upper} />
    </>,
  );
  await settle();
  await back();
  await waitFor(() => expect(upper).toHaveBeenCalledTimes(1));
  expect(lower).not.toHaveBeenCalled();
  await back();
  await waitFor(() => expect(lower).toHaveBeenCalledTimes(1));
  expect(window.location.hash).toBe("#before");
  cleanup();

  const lower2 = vi.fn();
  const upper2 = vi.fn();
  render(
    <>
      <Open open onClose={lower2} />
      <Open open onClose={upper2} />
    </>,
  );
  await settle();
  await follow("#people");
  expect(upper2).not.toHaveBeenCalled();
  await back();
  await waitFor(() => expect(upper2).toHaveBeenCalledTimes(1));
  expect(lower2).not.toHaveBeenCalled();
  expect(window.location.hash).toBe("#people");
  await back();
  await waitFor(() => expect(lower2).toHaveBeenCalledTimes(1));
  expect(window.location.hash).toBe("#people");
});

test("Back from a moved-to screen that is kept open (unsaved text) puts the screen back and Back closes it afterwards", async () => {
  window.location.hash = "#before";
  let keep = true;
  const close = vi.fn(() => (keep ? false : undefined));
  render(<Open open onClose={close} />);
  await settle();
  await follow("#people");
  await back();
  await waitFor(() => expect(close).toHaveBeenCalledTimes(1));
  // Kept: the person is on the screen they moved to, still with it open.
  await waitFor(() => expect(window.location.hash).toBe("#people"));
  keep = false;
  await back();
  await waitFor(() => expect(close).toHaveBeenCalledTimes(2));
  expect(window.location.hash).toBe("#people");
});

/** The browser steps back a moment after it is asked to, as a busy machine does; what the person opens meanwhile is a new entry. */
const lateBack = () => {
  const real = window.history.back.bind(window.history);
  return vi.spyOn(window.history, "back").mockImplementation(() => void window.setTimeout(real, 20));
};

test("a page opened just as a drawer closes stays open, and nothing under the drawer closes", async () => {
  window.location.hash = "#before";
  const under = vi.fn();
  const view = (open: boolean) => (
    <>
      <Open open onClose={under} />
      <Open open={open} onClose={vi.fn()} />
    </>
  );
  const { rerender } = render(view(true));
  await settle();
  const late = lateBack();
  rerender(view(false));
  window.location.hash = "#people";
  await act(() => new Promise<void>((done) => window.setTimeout(done, 80)));
  expect(late).toHaveBeenCalledTimes(1);
  late.mockRestore();
  await waitFor(() => expect(window.location.hash).toBe("#people"));
  expect(under).not.toHaveBeenCalled();
  // The page under it closes with Back, as it would have.
  await back();
  await waitFor(() => expect(under).toHaveBeenCalledTimes(1));
  expect(window.location.hash).toBe("#people");
});
