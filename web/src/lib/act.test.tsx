import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useQuery } from "@tanstack/react-query";
import { vi } from "vitest";
import { fakeApi, renderApp } from "../test-utils";
import { ApiError, MAY_STILL_FINISH } from "./api";
import { useAct } from "./act";
import { BannerSlot } from "../ui/BannerSlot";
import { Row } from "../ui/Row";
import { undoInOrder, type Undone } from "./undo-outcome";

// A failed action says so in a toast that offers Try again, which runs the same call again (and says what happened this time).
fakeApi({});

function Doer(props: { run: () => Promise<string> }) {
  const act = useAct();
  return (
    <button type="button" onClick={() => void act(props.run, (made) => ({ message: `Made ${made}.` }))}>
      Do it
    </button>
  );
}

const region = () => screen.getByRole("region", { name: "Notifications" });

test("a failed action's toast offers Try again, which runs the same call again and then says it worked", async () => {
  const user = userEvent.setup();
  const run = vi
    .fn<() => Promise<string>>()
    .mockRejectedValueOnce(new ApiError(503, "The server is busy."))
    .mockResolvedValueOnce("the note");
  renderApp(<Doer run={run} />);
  await user.click(screen.getByRole("button", { name: "Do it" }));
  expect(await within(region()).findByText("That didn't work. The server is busy.")).toBeInTheDocument();
  await user.click(within(region()).getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(run).toHaveBeenCalledTimes(2));
  expect(await within(region()).findByText("Made the note.")).toBeInTheDocument();
  // The failed toast went when it was used.
  expect(within(region()).queryByText(/That didn't work/)).toBeNull();
});

test("Try again that fails again offers Try again once more", async () => {
  const user = userEvent.setup();
  const run = vi.fn<() => Promise<string>>().mockRejectedValue(new ApiError(500, "Still no."));
  renderApp(<Doer run={run} />);
  await user.click(screen.getByRole("button", { name: "Do it" }));
  await user.click(await within(region()).findByRole("button", { name: "Try again" }));
  await waitFor(() => expect(run).toHaveBeenCalledTimes(2));
  expect(await within(region()).findByRole("button", { name: "Try again" })).toBeInTheDocument();
});

test("a signed-out failure says so and offers no Try again, since a retry cannot help", async () => {
  const user = userEvent.setup();
  renderApp(<Doer run={() => Promise.reject(new ApiError(401, "no token"))} />);
  await user.click(screen.getByRole("button", { name: "Do it" }));
  expect(await within(region()).findByText(/You're signed out/)).toBeInTheDocument();
  expect(within(region()).queryByRole("button", { name: "Try again" })).toBeNull();
});

test("a failed action's toast is a warning (not a check), and a done one's toast is said at once, before the screens have read again", async () => {
  const user = userEvent.setup();
  renderApp(<Doer run={() => Promise.reject(new ApiError(500, "No."))} />);
  await user.click(screen.getByRole("button", { name: "Do it" }));
  const failed = (await within(region()).findByText(/That didn't work/)).closest("[data-toast]") as HTMLElement;
  expect(failed.querySelector("[data-tone]")).toHaveAttribute("data-tone", "warn");
});

test("the toast for what was done does not wait for the open screens' reads", async () => {
  const user = userEvent.setup();
  let release: () => void = () => undefined;
  const slow = new Promise<string>((resolve) => (release = () => resolve("late")));
  function Slow() {
    useQuery({ queryKey: ["slow"], queryFn: () => slow });
    return <Doer run={() => Promise.resolve("the note")} />;
  }
  renderApp(<Slow />);
  await user.click(screen.getByRole("button", { name: "Do it" }));
  // The read of the other screen is still pending, and the toast is already up.
  expect(await within(region()).findByText("Made the note.")).toBeInTheDocument();
  release();
});

// A save that names its row is not a toast: the row says which thing was not saved, that the change is kept, and offers Try again.
function NamedRow(props: { run: () => Promise<string> }) {
  const act = useAct();
  return (
    <ul>
      <Row as="li" title="Pay the deposit" failedId="a1" menu={undefined} primary={<button type="button" onClick={() => void act(props.run, (made) => ({ message: `Made ${made}.` }), undefined, { fail: { id: "a1", what: "Pay the deposit" } })}>Do it</button>} />
    </ul>
  );
}

test("a failed save that names its row is shown under that row, naming the thing, with no toast, and Try again saves it", async () => {
  const user = userEvent.setup();
  const run = vi
    .fn<() => Promise<string>>()
    .mockRejectedValueOnce(new ApiError(500, "The app couldn't write to its folder."))
    .mockResolvedValueOnce("it");
  renderApp(
    <>
      <BannerSlot />
      <NamedRow run={run} />
    </>,
  );
  await user.click(screen.getByRole("button", { name: "Do it" }));
  await screen.findAllByRole("alert");
  const line = document.querySelector<HTMLElement>("[data-not-saved]")!;
  // Round 4 (r4-s3): the row keeps only the short mark; the sentence is the banner's.
  expect(line).toHaveTextContent("Not saved");
  expect(line).not.toHaveTextContent("wasn't saved");
  // The one Try again is in the page's banner, which names the thing too; the note under the row has none.
  const banner = document.querySelector<HTMLElement>("[data-not-saved-banner]")!;
  expect(banner).toHaveTextContent("“Pay the deposit” wasn't saved. The app couldn't write to its folder. Nothing is lost");
  expect(within(line).queryByRole("button", { name: "Try again" })).toBeNull();
  expect(within(region()).queryByText(/That didn't work/)).toBeNull();
  expect(document.querySelector("[data-row-failed]")).not.toBeNull();
  await user.click(within(banner).getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(run).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  expect(document.querySelector("[data-row-failed]")).toBeNull();
});

test("a failed save whose row is not on screen is a toast with Try again, never held where nothing draws it", async () => {
  const user = userEvent.setup();
  const run = vi.fn<() => Promise<string>>().mockRejectedValue(new ApiError(500, "The app couldn't write to its folder."));
  function Lone() {
    const act = useAct();
    return (
      <button type="button" onClick={() => void act(run, undefined, undefined, { fail: { id: "gone", what: "Pay the deposit" } })}>
        Do it
      </button>
    );
  }
  renderApp(<Lone />);
  await user.click(screen.getByRole("button", { name: "Do it" }));
  expect(await within(region()).findByText(/That didn't work/)).toBeInTheDocument();
  expect(within(region()).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

// An Undo the server could not do (the record changed since) is said as not undone, never as "Undone." (re-check 11, S-1711).
function UndoDoer(props: { undo: () => Promise<Undone> }) {
  const act = useAct();
  return (
    <button type="button" onClick={() => void act(() => Promise.resolve("x"), () => ({ message: "Saved the name.", undo: props.undo }))}>
      Do it
    </button>
  );
}

test("an Undo whose answer put nothing back says it couldn't undo, never Undone. (S-1711)", async () => {
  const user = userEvent.setup();
  renderApp(<UndoDoer undo={() => Promise.resolve({ restored: [], skipped: [{ ops: [0], reason: "changed since" }], kept: [] })} />);
  await user.click(screen.getByRole("button", { name: "Do it" }));
  await user.click(await within(region()).findByRole("button", { name: "Undo" }));
  expect(await within(region()).findByText(/Couldn't undo this/)).toBeInTheDocument();
  expect(within(region()).queryByText("Undone.")).not.toBeInTheDocument();
});

test("an Undo that put something back still says Undone. (S-1711)", async () => {
  const user = userEvent.setup();
  renderApp(<UndoDoer undo={() => Promise.resolve({ restored: [{ kind: "organization", id: "ORG-1" }], skipped: [], kept: [] })} />);
  await user.click(screen.getByRole("button", { name: "Do it" }));
  await user.click(await within(region()).findByRole("button", { name: "Undo" }));
  expect(await within(region()).findByText("Undone.")).toBeInTheDocument();
});

test("a call whose answer didn't come in time is said to be able to finish still, never to have failed, and what it is about is read again", async () => {
  const user = userEvent.setup();
  const read = vi.fn(async () => "sent");
  function Slow() {
    const act = useAct();
    useQuery({ queryKey: ["acts", "waiting"], queryFn: read });
    return (
      <button type="button" onClick={() => void act(() => Promise.reject(new ApiError(408, "", MAY_STILL_FINISH)), undefined, undefined, { also: ["acts"] })}>
        Send it
      </button>
    );
  }
  renderApp(<Slow />);
  await waitFor(() => expect(read).toHaveBeenCalledTimes(1));
  await user.click(screen.getByRole("button", { name: "Send it" }));
  expect(await within(region()).findByText(/It may still finish/)).toBeInTheDocument();
  expect(within(region()).queryByText(/didn't work/)).toBeNull();
  expect(within(region()).queryByRole("button", { name: "Try again" })).toBeNull();
  await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
});

/** Do it, press Undo, and what the page says then. */
async function undoSays(undo: () => Promise<Undone>, words: RegExp) {
  const user = userEvent.setup();
  renderApp(<UndoDoer undo={undo} />);
  await user.click(screen.getByRole("button", { name: "Do it" }));
  await user.click(await within(region()).findByRole("button", { name: "Undo" }));
  expect(await within(region()).findByText(words)).toBeInTheDocument();
  return user;
}

test("an Undo the network cut off says it didn't work and keeps its Undo, and a second press takes it back", async () => {
  let tries = 0;
  const undo = vi.fn(async (): Promise<Undone> => {
    tries += 1;
    if (tries === 1) throw new TypeError("network down");
    return { undo: "done" };
  });
  const user = await undoSays(undo, /Couldn't undo this\. Try again/);
  expect(within(region()).queryByText(/changed since/)).toBeNull();
  await user.click(within(region()).getByRole("button", { name: "Undo" }));
  expect(await within(region()).findByText("Undone.")).toBeInTheDocument();
  expect(undo).toHaveBeenCalledTimes(2);
});

test("an Undo the server refused says the server's reason, not that it changed since", async () => {
  await undoSays(() => Promise.reject(new ApiError(400, "The mail service said no.")), /The mail service said no\./);
  expect(within(region()).queryByText(/changed since/)).toBeNull();
  expect(within(region()).getByRole("button", { name: "Undo" })).toBeInTheDocument();
});

test("an Undo whose answer didn't come in time says it may still finish", async () => {
  await undoSays(() => Promise.reject(new ApiError(408, "", MAY_STILL_FINISH)), /may still finish/);
});

test("an Undo refused because it changed since says so, and offers no second try", async () => {
  await undoSays(() => Promise.reject(new ApiError(409, "It changed.", "look-again")), /changed since/);
  expect(within(region()).queryByRole("button", { name: "Undo" })).toBeNull();
});

test("an Undo that took back some says how many and the first reason, and its Undo tries only what is left", async () => {
  const first = vi.fn(async (): Promise<Undone> => ({ undo: "done" }));
  let refusals = 0;
  const second = vi.fn(async (): Promise<Undone> => {
    refusals += 1;
    return refusals === 1 ? { undo: "refused", reason: "The folder is gone." } : { undo: "done" };
  });
  const user = await undoSays(() => undoInOrder([first, second]), /The folder is gone\./);
  await user.click(within(region()).getByRole("button", { name: "Undo" }));
  expect(await within(region()).findByText("Undone.")).toBeInTheDocument();
  expect(first).toHaveBeenCalledTimes(1);
  expect(second).toHaveBeenCalledTimes(2);
});

test("an Undo nobody knows the end of is counted apart from those that are as they were", async () => {
  const done = vi.fn(async (): Promise<Undone> => ({ undo: "done" }));
  const no = vi.fn(async (): Promise<Undone> => ({ undo: "refused", reason: "The folder is gone." }));
  const lost = vi.fn(async (): Promise<Undone> => Promise.reject(new ApiError(408, "may-still-finish")));
  await undoSays(() => undoInOrder([done, no, lost]), /^Took back 1\. 1 is still as it was: The folder is gone\. It isn't certain whether 1 came back\.$/);
  expect(await undoInOrder([lost, lost])).toMatchObject({ undo: "refused", unsure: true });
});

test("several undos each run whatever became of the one before, and answer for all of them together", async () => {
  const ran: string[] = [];
  const answer = (name: string, restored: number[]) => async () => {
    ran.push(name);
    return { restored, kept: [] };
  };
  expect(await undoInOrder([answer("second", [0]), answer("first", [])])).toMatchObject({ undo: "partly", back: 1, left: 1 });
  expect(ran).toEqual(["second", "first"]);
  expect(await undoInOrder([answer("second", []), answer("first", [])])).toMatchObject({ undo: "refused", changed: true });
  expect(await undoInOrder([answer("second", [0]), answer("first", [1])])).toEqual({ restored: [0, 1], kept: [] });
});

test("a press refused because the thing changed somewhere else says nothing was saved and to choose again, and never that the change is kept (S-2123)", async () => {
  const user = userEvent.setup();
  const changed = new ApiError(409, "That changed since you last looked. It is up to date now, so look again and choose again.", "look-again");
  const run = vi.fn<() => Promise<string>>().mockRejectedValue(changed);
  function NamedDoer() {
    const act = useAct();
    return (
      <button type="button" onClick={() => void act(run, undefined, undefined, { fail: { id: "a-1", what: "Send the plan" } })}>
        Do it
      </button>
    );
  }
  renderApp(<NamedDoer />);
  await user.click(screen.getByRole("button", { name: "Do it" }));
  expect(await within(region()).findByText("“Send the plan” changed somewhere else since you last looked, so nothing was saved. It is up to date now: choose again if you still want to.")).toBeInTheDocument();
  expect(within(region()).queryByRole("button", { name: "Try again" })).toBeNull();
  expect(document.body).not.toHaveTextContent(/Nothing is lost|kept here/);
});

test("a failed save's message can be put away, and its row stops saying it too", async () => {
  const user = userEvent.setup();
  const run = vi.fn<() => Promise<string>>().mockRejectedValue(new ApiError(409, "That to-do was dropped."));
  renderApp(
    <>
      <BannerSlot />
      <NamedRow run={run} />
    </>,
  );
  await user.click(screen.getByRole("button", { name: "Do it" }));
  const banner = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-not-saved-banner]");
    expect(found).not.toBeNull();
    return found!;
  });
  await user.click(within(banner).getByRole("button", { name: "Put this message away: Pay the deposit" }));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(document.querySelector("[data-row-failed]")).toBeNull();
  // Putting it away tries nothing again.
  expect(run).toHaveBeenCalledTimes(1);
});
