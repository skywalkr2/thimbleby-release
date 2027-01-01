import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { answeredWrites, api, type ApiError } from "./api";
import { clearIfUnchanged } from "./clear-if-unchanged";
import { vi } from "vitest";
import { ActScope, NO_RECORD_ACTS, PUT_OFF_WRITES, useAct } from "./act";
import { invalidateFor, noteOwnRefresh } from "./live";
import { broadRefreshes, positionAnsweredSince, runWrite } from "./write";
import { undone } from "./undo-outcome";

fakeApi({});

/** A call that stays open until the test lets it answer. */
function held<T>() {
  let release: (v: T) => void = () => undefined;
  const promise = new Promise<T>((resolve) => (release = resolve));
  return { promise, release };
}

test("two writes with the same key go out in order: the second leaves only after the first has answered, even a failed one", async () => {
  const client = new QueryClient();
  const first = held<string>();
  const order: string[] = [];
  const a = runWrite(client, () => (order.push("a sent"), first.promise), { key: "settings" });
  const b = runWrite(
    client,
    () => {
      order.push("b sent");
      return Promise.resolve("b");
    },
    { key: "settings", touches: [] },
  );
  const other = runWrite(client, () => (order.push("other sent"), Promise.resolve("o")), { key: "elsewhere", touches: [] });
  await other;
  // A different key never waits; the same key does.
  expect(order).toEqual(["a sent", "other sent"]);
  first.release("a");
  await a;
  expect(await b).toBe("b");
  expect(order).toEqual(["a sent", "other sent", "b sent"]);
});

test("a failed write does not stop the next one with its key", async () => {
  const client = new QueryClient();
  const a = runWrite(client, () => Promise.reject(new Error("no")), { key: "k", touches: [] });
  const b = runWrite(client, () => Promise.resolve("ok"), { key: "k", touches: [] });
  await expect(a).rejects.toThrow("no");
  expect(await b).toBe("ok");
});

function Reader(props: { family: string; fetches: Record<string, number> }) {
  useQuery({
    queryKey: [props.family],
    queryFn: () => {
      props.fetches[props.family] = (props.fetches[props.family] ?? 0) + 1;
      return Promise.resolve(props.fetches[props.family]);
    },
  });
  return null;
}

test("after a write only the families it names read again; another family's screen does not", async () => {
  const fetches: Record<string, number> = {};
  const view = renderApp(
    <>
      <Reader family="people" fetches={fetches} />
      <Reader family="projects" fetches={fetches} />
    </>,
  );
  await waitFor(() => expect(fetches).toEqual({ people: 1, projects: 1 }));
  await runWrite(view.client, () => Promise.resolve(1), { touches: ["people"] });
  await waitFor(() => expect(fetches.people).toBe(2));
  expect(fetches.projects).toBe(1);
});

test("a write that names kinds reads again the families that show them, and one that names nothing reads everything and is counted", async () => {
  const fetches: Record<string, number> = {};
  const view = renderApp(
    <>
      <Reader family="people" fetches={fetches} />
      <Reader family="today" fetches={fetches} />
    </>,
  );
  await waitFor(() => expect(fetches).toEqual({ people: 1, today: 1 }));
  const before = broadRefreshes.count;
  await runWrite(view.client, () => Promise.resolve(1), { kinds: ["look"] });
  await waitFor(() => expect(fetches.today).toBe(2));
  expect(fetches.people).toBe(1);
  expect(broadRefreshes.count).toBe(before);
  await runWrite(view.client, () => Promise.resolve(1));
  await waitFor(() => expect(fetches).toEqual({ people: 2, today: 3 }));
  expect(broadRefreshes.count).toBe(before + 1);
});

test("the toast for a write shows before any screen has finished reading again", async () => {
  const user = userEvent.setup();
  const slow = held<string>();
  let calls = 0;
  function Screen() {
    useQuery({ queryKey: ["slow"], queryFn: () => (++calls === 1 ? Promise.resolve("first") : slow.promise) });
    const act = useAct();
    return (
      <button type="button" onClick={() => void act(() => Promise.resolve("x"), () => ({ message: "Saved." }), undefined, { touches: ["slow"] })}>
        Save
      </button>
    );
  }
  renderApp(<Screen />);
  await waitFor(() => expect(calls).toBe(1));
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await within(screen.getByRole("region", { name: "Notifications" })).findByText("Saved.")).toBeInTheDocument();
  expect(calls).toBe(2);
  slow.release("done");
});

test("a form keeps what was typed while its save was on its way", async () => {
  const user = userEvent.setup();
  const answer = held<string>();
  function Form() {
    const [text, setText] = useState("");
    const act = useAct();
    return (
      <>
        <input aria-label="Note" value={text} onChange={(e) => setText(e.target.value)} />
        <button
          type="button"
          onClick={() => {
            const sent = text;
            void act(() => answer.promise, () => ({ message: "Saved." }), undefined, { key: "note", touches: [] }).then(() => clearIfUnchanged(setText, sent));
          }}
        >
          Add
        </button>
      </>
    );
  }
  renderApp(<Form />);
  await user.type(screen.getByLabelText("Note"), "one");
  await user.click(screen.getByRole("button", { name: "Add" }));
  await user.type(screen.getByLabelText("Note"), " two");
  answer.release("ok");
  await screen.findByText("Saved.");
  await waitFor(() => expect(screen.getByLabelText("Note")).toHaveValue("one two"));
});

test("the live event that echoes the person's own write skips a read in flight, but never one already finished: another writer's change of the same kind is read", async () => {
  const fetches: Record<string, number> = {};
  const answers: Array<() => void> = [];
  function Slow() {
    useQuery({
      queryKey: ["today"],
      queryFn: () => {
        fetches.today = (fetches.today ?? 0) + 1;
        // The first read answers at once; later ones wait until the test lets them.
        return fetches.today === 1 ? Promise.resolve(1) : new Promise<number>((resolve) => answers.push(() => resolve(fetches.today ?? 0)));
      },
    });
    return null;
  }
  const view = renderApp(<Slow />);
  await waitFor(() => expect(fetches.today).toBe(1));
  const writing = runWrite(view.client, () => Promise.resolve(1), { kinds: ["look"] });
  await waitFor(() => expect(fetches.today).toBe(2));
  // The person's own refresh is still reading: the echo of the same write does not start a second read.
  invalidateFor(view.client, JSON.stringify({ kinds: ["look"] }));
  expect(fetches.today).toBe(2);
  answers.shift()?.();
  await writing;
  // The write answered before its refresh; wait for the refresh itself to finish.
  await waitFor(() => expect(view.client.isFetching()).toBe(0));
  // The refresh has finished. The assistant writes the same kind a moment later: that event reads.
  invalidateFor(view.client, JSON.stringify({ kinds: ["look"] }));
  await waitFor(() => expect(fetches.today).toBe(3));
  answers.shift()?.();
  // Work of another kind reads too, and so does the same echo long after.
  invalidateFor(view.client, JSON.stringify({ kinds: ["look", "changes"] }));
  await waitFor(() => expect(fetches.today).toBe(4));
  answers.shift()?.();
  noteOwnRefresh(view.client, ["look"], Date.now() - 60_000);
  invalidateFor(view.client, JSON.stringify({ kinds: ["look"] }));
  await waitFor(() => expect(fetches.today).toBe(5));
  answers.shift()?.();
});

test("the live event of the person's own write, which names a ledger position no later than the answer's, reads nothing again, even a read that has finished; an event past it reads", async () => {
  const fetches: Record<string, number> = {};
  function Today() {
    useQuery({ queryKey: ["today"], queryFn: () => Promise.resolve((fetches.today = (fetches.today ?? 0) + 1)) });
    return null;
  }
  const view = renderApp(<Today />);
  await waitFor(() => expect(fetches.today).toBe(1));
  noteOwnRefresh(view.client, ["look"], Date.now(), 10);
  // Its news ends at the answer's position: the write's own reads had it.
  invalidateFor(view.client, JSON.stringify({ kinds: ["look"], position: 10 }));
  invalidateFor(view.client, JSON.stringify({ kinds: ["look"], position: 7 }));
  await waitFor(() => expect(view.client.isFetching()).toBe(0));
  expect(fetches.today).toBe(1);
  // Past it, another writer wrote the same kind: that reads.
  invalidateFor(view.client, JSON.stringify({ kinds: ["look"], position: 11 }));
  await waitFor(() => expect(fetches.today).toBe(2));
  // An event that names no position (an older server) reads, as it did.
  invalidateFor(view.client, JSON.stringify({ kinds: ["look"] }));
  await waitFor(() => expect(fetches.today).toBe(3));
});

test("the news of the person's own write that waited behind other reads is not read again, however late; a change outside the ledger is", async () => {
  const client = new QueryClient();
  const seed = () => [["people"], ["setup"], ["today", "queue"]].forEach((key) => client.setQueryData(key, []));
  const stale = () => client.getQueryCache().getAll().filter((query) => query.state.isInvalidated).map((query) => String(query.queryKey[0]));
  const late = Date.now() - 60_000;
  seed();
  noteOwnRefresh(client, ["person"], late, 10);
  invalidateFor(client, JSON.stringify({ kinds: ["person"], position: 10 }));
  expect(stale()).toEqual([]);
  // A screen the server names beside the kinds may have changed since, with no place in the ledger to tell.
  invalidateFor(client, JSON.stringify({ kinds: ["person"], position: 10, families: ["setup"] }));
  expect(stale()).toEqual(["setup"]);
  seed();
  noteOwnRefresh(client, [], late, 10, null); // the write read everything again
  invalidateFor(client, JSON.stringify({ kinds: ["person"], position: 10 }));
  expect(stale()).toEqual([]);
  invalidateFor(client, JSON.stringify({ kinds: [], position: 10 })); // a setting changed since
  expect(stale()).toHaveLength(3);
});

test("the stream's news of the person's own write that comes before the write's answer is not read again, and news past the answer's position is", async () => {
  const fetches: Record<string, number> = {};
  function Today() {
    useQuery({ queryKey: ["today"], queryFn: () => Promise.resolve((fetches.today = (fetches.today ?? 0) + 1)) });
    return null;
  }
  const view = renderApp(<Today />);
  await waitFor(() => expect(fetches.today).toBe(1));
  let answer: () => void = () => undefined;
  const writing = runWrite(
    view.client,
    () =>
      new Promise<number>((resolve) => {
        answer = () => {
          answeredWrites.seq += 1;
          answeredWrites.entries.push({ seq: answeredWrites.seq, kinds: ["look"], position: 20 });
          resolve(1);
        };
      }),
  );
  // The stream tells of the write while the write is still out.
  invalidateFor(view.client, JSON.stringify({ kinds: ["look"], position: 20 }));
  expect(fetches.today).toBe(1);
  answer();
  await writing;
  await waitFor(() => expect(fetches.today).toBe(2));
  await waitFor(() => expect(view.client.isFetching()).toBe(0));
  // Only the write's own reads were made.
  expect(fetches.today).toBe(2);
  // News past the answer's position reads.
  invalidateFor(view.client, JSON.stringify({ kinds: ["look"], position: 21 }));
  await waitFor(() => expect(fetches.today).toBe(3));
});

test("a write keeps the ledger position its answer named, for the event that echoes it", async () => {
  const view = renderApp(<span />);
  const since = answeredWrites.seq;
  answeredWrites.seq += 1;
  answeredWrites.entries.push({ seq: answeredWrites.seq, kinds: ["look"], position: 12 });
  expect(positionAnsweredSince(since)).toBe(12);
  answeredWrites.seq += 1;
  answeredWrites.entries.push({ seq: answeredWrites.seq, kinds: ["look"], position: null });
  expect(positionAnsweredSince(since)).toBeNull();
  expect(view.client).toBeTruthy();
});

test("a write is done at the server's answer: it never waits for the reads that follow it", async () => {
  let release: () => void = () => undefined;
  function Slow() {
    useQuery({ queryKey: ["today"], queryFn: () => new Promise<number>((resolve) => (release = () => resolve(2))) });
    return null;
  }
  const view = renderApp(<Slow />);
  release();
  await waitFor(() => expect(view.client.isFetching()).toBe(0));
  let done = false;
  const writing = runWrite(view.client, () => Promise.resolve("saved"), { kinds: ["look"] }).then((r) => {
    done = true;
    return r;
  });
  await expect(writing).resolves.toBe("saved");
  // The screen's read is still out: the write did not wait for it.
  expect(done).toBe(true);
  expect(view.client.isFetching()).toBeGreaterThan(0);
  release();
});

test("a write that names nothing reads again only what the server said it changed", async () => {
  const fetches: Record<string, number> = {};
  function Both() {
    useQuery({ queryKey: ["today"], queryFn: () => ((fetches.today = (fetches.today ?? 0) + 1), Promise.resolve(1)) });
    useQuery({ queryKey: ["settings"], queryFn: () => ((fetches.settings = (fetches.settings ?? 0) + 1), Promise.resolve(1)) });
    return null;
  }
  const view = renderApp(<Both />);
  await waitFor(() => expect(fetches.today).toBe(1));
  await waitFor(() => expect(fetches.settings).toBe(1));
  const broad = broadRefreshes.count;
  // The server's answer names the kinds the write changed.
  await runWrite(view.client, async () => {
    answeredWrites.seq += 1;
    answeredWrites.entries.push({ seq: answeredWrites.seq, kinds: ["action"], position: null });
    return 1;
  });
  await waitFor(() => expect(fetches.today).toBe(2));
  expect(fetches.settings).toBe(1);
  expect(broadRefreshes.count).toBe(broad);
});

// H1-01 and H1-05: a double press sends the change once.
test("a second press of the same action while the first is out sends nothing and says nothing", async () => {
  const user = userEvent.setup();
  const answer = held<string>();
  const run = vi.fn(() => answer.promise);
  function Button1() {
    const act = useAct();
    return (
      <button type="button" onClick={() => void act(run, () => ({ message: "Closed." }), undefined, { once: "close:1" })}>
        Close it
      </button>
    );
  }
  renderApp(<Button1 />);
  await user.dblClick(screen.getByRole("button", { name: "Close it" }));
  answer.release("done");
  expect(await within(screen.getByRole("region", { name: "Notifications" })).findByText("Closed.")).toBeInTheDocument();
  expect(run).toHaveBeenCalledTimes(1);
  expect(within(screen.getByRole("region", { name: "Notifications" })).queryAllByText("Closed.")).toHaveLength(1);
});

test("inside one part of a screen (an ActScope) a second action while the first is out is ignored, and another part is not held up", async () => {
  const user = userEvent.setup();
  const answer = held<string>();
  const first = vi.fn(() => answer.promise);
  const second = vi.fn(() => Promise.resolve("two"));
  const other = vi.fn(() => Promise.resolve("other"));
  function InScope(props: { label: string; run: () => Promise<string> }) {
    const act = useAct();
    return (
      <button type="button" onClick={() => void act(props.run, () => ({ message: `${props.label} done.` }))}>
        {props.label}
      </button>
    );
  }
  renderApp(
    <>
      <ActScope.Provider value="line-1">
        <InScope label="Close" run={first} />
        <InScope label="Keep" run={second} />
      </ActScope.Provider>
      <ActScope.Provider value="line-2">
        <InScope label="Other" run={other} />
      </ActScope.Provider>
    </>,
  );
  await user.click(screen.getByRole("button", { name: "Close" }));
  await user.click(screen.getByRole("button", { name: "Keep" }));
  await user.click(screen.getByRole("button", { name: "Other" }));
  expect(second).not.toHaveBeenCalled();
  expect(other).toHaveBeenCalledTimes(1);
  answer.release("done");
  await waitFor(() => expect(within(screen.getByRole("region", { name: "Notifications" })).getByText("Close done.")).toBeInTheDocument());
});

const LOOK_AGAIN = "That changed since you last looked. It is up to date now, so look again and choose again.";

/** Three buttons that save the same record under one name: the same words twice, and other words. */
function Saves(props: { onError?: (err: unknown) => void }) {
  const act = useAct();
  const save = (text: string) => () => void act(() => api.editRecord({ kind: "action", id: "A-1", fields: { text }, read_version: 3 }), () => ({ message: "Saved it." }), props.onError, { once: "edit:A-1" });
  return (
    <>
      <button type="button" onClick={save("One")}>
        Save one
      </button>
      <button type="button" onClick={save("Two")}>
        Save two
      </button>
    </>
  );
}
/** The first save works; the ones after it rest on what was there before it, so they are refused, the third for a reason of its own when one is given. */
const refusesTheSecond = (third?: string) => {
  let sent = 0;
  return fakeApi({ "POST records/edit": () => (++sent === 1 ? { changeset: "CS-1" } : sent === 3 && third ? new Refuse(409, third) : new Refuse(409, LOOK_AGAIN, { "X-Cockpit-Needs": "look-again" })) });
};

test("a refusal of 'changed since you looked' for the person's own second press just after it worked is silent, and any other refusal is said", async () => {
  const user = userEvent.setup();
  const calls = refusesTheSecond("Pick a person first.");
  const onError = vi.fn();
  renderApp(<Saves onError={onError} />);
  await user.click(screen.getByRole("button", { name: "Save one" }));
  await within(screen.getByRole("region", { name: "Notifications" })).findByText("Saved it.");
  await user.click(screen.getByRole("button", { name: "Save one" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST records/edit")).toHaveLength(2));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(onError).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Save one" }));
  await waitFor(() => expect(onError).toHaveBeenCalledTimes(1));
  expect(onError.mock.calls[0][0]).toMatchObject({ detail: "Pick a person first." });
});

test("a second save that holds something new says it was refused, however soon after the first (S-2052)", async () => {
  const user = userEvent.setup();
  refusesTheSecond();
  renderApp(<Saves />);
  await user.click(screen.getByRole("button", { name: "Save one" }));
  const said = within(screen.getByRole("region", { name: "Notifications" }));
  await said.findByText("Saved it.");
  await user.click(screen.getByRole("button", { name: "Save two" }));
  // The change that came first is the person's own, so it is never said to be from somewhere else, and Try again would only be refused again.
  expect(await said.findByText(/^Your earlier change to this was saved, so this one wasn't\./)).toBeInTheDocument();
  expect(said.queryByRole("button", { name: "Try again" })).toBeNull();
  // Pressed again with the same new words, it is still not what was saved, so it is said again.
  await user.click(screen.getByRole("button", { name: "Save two" }));
  await waitFor(() => expect(said.getAllByText(/^Your earlier change to this was saved/).length).toBeGreaterThan(0));
});

test("a refusal is the person's own doing only when a save made here changed the same field of the same record since it was read (S-2057)", async () => {
  const edit = (id: string, fields: Record<string, unknown>, read_version: number) => api.editRecord({ kind: "action", id, fields, read_version });
  let refuse = false;
  fakeApi({ "POST records/edit": () => (refuse ? new Refuse(409, LOOK_AGAIN, { "X-Cockpit-Needs": "look-again" }) : { changeset: "CS-1" }) });
  const own = async (run: () => Promise<unknown>) => {
    refuse = true;
    const err = await run().then(() => null, (e: unknown) => e as ApiError);
    refuse = false;
    return err?.own;
  };
  // Nothing was saved here yet: it was changed somewhere else.
  expect(await own(() => edit("A-1", { text: "Two" }, 3))).toBe(false);
  await edit("A-1", { text: "One" }, 3);
  expect(await own(() => edit("A-1", { text: "Two" }, 3))).toBe(true);
  // Another field, another record, or a read made after that save: someone else changed it.
  expect(await own(() => edit("A-1", { due: "2026-11-04" }, 3))).toBe(false);
  expect(await own(() => edit("A-2", { text: "Two" }, 3))).toBe(false);
  expect(await own(() => edit("A-1", { text: "Two" }, 4))).toBe(false);
});

test("an act that changes no record reads the screens it names, even when its answer carries kinds another writer changed meanwhile", async () => {
  const fetches: Record<string, number> = {};
  function Screens() {
    useQuery({ queryKey: ["sign-ins"], queryFn: () => Promise.resolve((fetches.signIns = (fetches.signIns ?? 0) + 1)) });
    return null;
  }
  let act: ReturnType<typeof useAct> = (() => Promise.resolve(undefined)) as unknown as ReturnType<typeof useAct>;
  function Grab() {
    act = useAct();
    return null;
  }
  const view = renderApp(
    <>
      <Screens />
      <Grab />
    </>,
  );
  await waitFor(() => expect(fetches.signIns).toBe(1));
  await act(
    () => {
      answeredWrites.seq += 1;
      answeredWrites.entries.push({ seq: answeredWrites.seq, kinds: ["request"], position: 1474 });
      return Promise.resolve(1);
    },
    undefined,
    undefined,
    { also: ["sign-ins"] },
  );
  await waitFor(() => expect(fetches.signIns).toBe(2));
  await waitFor(() => expect(view.client.isFetching()).toBe(0));
});

// Every act that changes no record (S-0593): its answer carries only what another writer changed at the same moment, and the screens
// that show the act's own result are read again all the same. One case per family in `NO_RECORD_ACTS`, each over the families its
// screens read.
const SCREENS_OF: Record<keyof typeof NO_RECORD_ACTS, string[]> = {
  signOut: ["sign-ins", "watch", "status", "today"],
  signIn: ["sign-ins", "watch", "mail-services", "status", "today"],
  readSource: ["watch", "sign-ins", "mail-services", "status", "today", "waiting"],
  checkAccount: ["ai-accounts", "ai-endpoints", "status", "today", "setup"],
  readWeek: ["week-ahead", "brief", "today"],
  sawWhatsNew: ["whats-new", "today"],
};

for (const family of Object.keys(NO_RECORD_ACTS) as Array<keyof typeof NO_RECORD_ACTS>) {
  test(`the ${family} act reads each of its screens again when its answer names only another writer's kinds`, async () => {
    const fetches: Record<string, number> = {};
    const names = SCREENS_OF[family];
    function Screens() {
      for (const name of names) {
        // eslint-disable-next-line react-hooks/rules-of-hooks
        useQuery({ queryKey: [name], queryFn: () => Promise.resolve((fetches[name] = (fetches[name] ?? 0) + 1)) });
      }
      return null;
    }
    let act: ReturnType<typeof useAct> = (() => Promise.resolve(undefined)) as unknown as ReturnType<typeof useAct>;
    function Grab() {
      act = useAct();
      return null;
    }
    const view = renderApp(
      <>
        <Screens />
        <Grab />
      </>,
    );
    await waitFor(() => expect(names.every((n) => fetches[n] === 1)).toBe(true));
    await act(
      () => {
        answeredWrites.seq += 1;
        answeredWrites.entries.push({ seq: answeredWrites.seq, kinds: ["request"], position: 1474 });
        return Promise.resolve(1);
      },
      undefined,
      undefined,
      NO_RECORD_ACTS[family],
    );
    await waitFor(() => expect(names.filter((n) => fetches[n] === 2)).toEqual(names));
    await waitFor(() => expect(view.client.isFetching()).toBe(0));
  });
}

// A put-off's write names only a signal, and the stream names Follow-ups and the people views for it alone, so the write
// itself reads them again: with the stream silent, the put-off and its Undo each refresh both.
test("putting something off and its Undo each read Follow-ups and the people views again with no news from the stream", async () => {
  const user = userEvent.setup();
  const fetches: Record<string, number> = {};
  const signalWrite = () => {
    answeredWrites.seq += 1;
    answeredWrites.entries.push({ seq: answeredWrites.seq, kinds: ["signal"], position: 2000 + answeredWrites.seq });
    return Promise.resolve({ signal: "SG-1" });
  };
  function PutOff() {
    const act = useAct();
    return (
      <button type="button" onClick={() => void act(signalWrite, () => ({ message: "Put off.", undo: () => undone(signalWrite()) }), undefined, PUT_OFF_WRITES)}>
        Put off
      </button>
    );
  }
  const view = renderApp(
    <>
      <Reader family="followups" fetches={fetches} />
      <Reader family="people" fetches={fetches} />
      <PutOff />
    </>,
  );
  await waitFor(() => expect([fetches.followups, fetches.people]).toEqual([1, 1]));
  await user.click(screen.getByRole("button", { name: "Put off" }));
  await waitFor(() => expect([fetches.followups, fetches.people]).toEqual([2, 2]));
  const toasts = screen.getByRole("region", { name: "Notifications" });
  await within(toasts).findByText("Put off.");
  await user.click(within(toasts).getByRole("button", { name: /undo/i }));
  await waitFor(() => expect([fetches.followups, fetches.people]).toEqual([3, 3]));
  await waitFor(() => expect(view.client.isFetching()).toBe(0));
});

test("an owner changed on the to-do and then on its promise is the person's own earlier change, and one side's roles are never another's (S-2057, S-2056)", async () => {
  fakeApi({
    "POST records/edit": () => ({ changeset: "CS-1" }),
    "POST promises/A-1/correct": () => new Refuse(409, LOOK_AGAIN, { "X-Cockpit-Needs": "look-again" }),
    "POST sides/PRJ-a/people/P-1": () => ({ changeset: "CS-2" }),
    "POST sides/PRJ-b/people/P-1": () => new Refuse(409, LOOK_AGAIN, { "X-Cockpit-Needs": "look-again" }),
  });
  const own = (call: Promise<unknown>) => call.then(() => null, (err: ApiError) => err.own);
  await api.editRecord({ kind: "action", id: "A-1", fields: { owners: [{ person: "P-2" }] }, read_version: 3 });
  expect(await own(api.correctPromise("A-1", { owner: "P-3", read_version: 3 }))).toBe(true);
  expect(await own(api.correctPromise("A-1", { due: "2026-12-24", read_version: 3 }))).toBe(false);
  await api.editMembership("PRJ-a", "P-1", { roles: [{ name: "editor" }], read_version: 4 });
  expect(await own(api.editMembership("PRJ-b", "P-1", { roles: [{ name: "tester" }], read_version: 4 }))).toBe(false);
});
