import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { Refuse, fakeApi, renderApp } from "../test-utils";
import { Passwords } from "./Passwords";
import { RememberPasswordButton, textsOf, useRememberPassword } from "./RememberPassword";

// The passwords and codes the app keeps (design 7.9), and the one form that remembers one. Every value is made up.

const VALUE = "blue river stone";
const row = (id: string, name: string, over: Partial<S["PasswordRow"]> = {}): S["PasswordRow"] => ({ id, version: 1, name, earlier: false, where: null, ...over });
const WIFI = row("KEPT-1", "wifi password", { where: { kind: "fact", id: "FACT-1", title: "The wifi password is …" } });

function show(start: S["PasswordRow"][], extra: Record<string, (body: unknown) => unknown> = {}) {
  let rows = start;
  const calls = fakeApi({
    "GET passwords": () => ({ rows }),
    "POST passwords/show": () => ({ value: VALUE }),
    "POST passwords": (body) => {
      rows = [...rows, row("KEPT-9", (body as S["PasswordKeepIn"]).name)];
      return { changeset: "CS-1" };
    },
    "POST passwords/not-one": (body) => {
      rows = rows.filter((r) => r.id !== (body as S["PasswordOf"]).id);
      return { changeset: "CS-2" };
    },
    "POST changesets/CS-2/undo": () => {
      rows = start;
      return { undone: [], restored: [], kept: [] };
    },
    ...extra,
  });
  renderApp(<Passwords />);
  return calls;
}
const sent = (calls: ReturnType<typeof fakeApi>, route: string) => calls.filter((c) => c.route === route).map((c) => c.body);

test("a row says what it is for and where it stands, and shows the value only when asked", async () => {
  const user = userEvent.setup();
  const calls = show([WIFI, row("KEPT-2", "wifi password", { earlier: true })]);
  const list = await screen.findByRole("list", { name: "Passwords and codes" });
  const [first, old] = within(list).getAllByRole("listitem");
  expect(within(first).getByRole("link", { name: "The wifi password is …" })).toHaveAttribute("href", expect.stringMatching(/#records\/fact\/FACT-1$/));
  expect(old).toHaveTextContent("An old one");
  expect(document.body).not.toHaveTextContent(VALUE);
  expect(sent(calls, "POST passwords/show")).toEqual([]);
  await user.click(within(first).getByRole("button", { name: "Show wifi password" }));
  expect(await within(first).findByText(VALUE)).toBeInTheDocument();
  expect(sent(calls, "POST passwords/show")).toEqual([{ id: "KEPT-1", version: 1 }]);
  await user.click(within(first).getByRole("button", { name: "Hide wifi password" }));
  expect(document.body).not.toHaveTextContent(VALUE);
});

test("a value that can't be shown any more says why beside its row", async () => {
  const user = userEvent.setup();
  show([WIFI], { "POST passwords/show": () => new Refuse(409, "That changed since you opened this. Look at the list again.") });
  await user.click(await screen.findByRole("button", { name: "Show wifi password" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("That changed since you opened this.");
});

test("saying that one is none acts at once, with Undo, and the cursor stays on the page", async () => {
  const user = userEvent.setup();
  const calls = show([WIFI]);
  await user.click(await screen.findByRole("button", { name: "More actions for wifi password" }));
  await user.click(screen.getByRole("menuitem", { name: "Not a password or code" }));
  expect(await screen.findByText("wifi password is no longer treated as a password or code.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("list", { name: "Passwords and codes" })).toBeNull());
  await user.click(screen.getByRole("button", { name: /Undo/ }));
  expect(await screen.findByRole("button", { name: "Show wifi password" })).toBeInTheDocument();
  expect(sent(calls, "POST passwords/not-one")).toEqual([{ id: "KEPT-1", version: 1 }]);
});

test("changing one starts from its name, asks for the new value, and sends the row it takes the place of", async () => {
  const user = userEvent.setup();
  const calls = show([WIFI]);
  await user.click(await screen.findByRole("button", { name: "More actions for wifi password" }));
  await user.click(screen.getByRole("menuitem", { name: "Change" }));
  const form = await screen.findByRole("dialog", { name: "Change a password or code" });
  expect(within(form).getByRole("textbox", { name: "What it is for" })).toHaveValue("wifi password");
  await user.type(within(form).getByRole("textbox", { name: "The new password or code" }), "green lamp post");
  await user.click(within(form).getByRole("button", { name: "Remember it" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(sent(calls, "POST passwords")).toEqual([{ name: "wifi password", value: "green lamp post", instead: { id: "KEPT-1", version: 1 } }]);
  expect(await screen.findByText("Changed: wifi password.")).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent("green lamp post");
});

test("an empty list says what it is for and offers the form", async () => {
  const user = userEvent.setup();
  show([]);
  await user.click(await screen.findByRole("button", { name: "Remember a password or code" }));
  expect(await screen.findByRole("dialog", { name: "Remember a password or code" })).toBeInTheDocument();
});

test("a long list shows its first rows, and the rest at a press", async () => {
  const user = userEvent.setup();
  show(Array.from({ length: 23 }, (_, i) => row(`KEPT-${i}`, `Locker ${i}`)));
  const list = await screen.findByRole("list", { name: "Passwords and codes" });
  expect(within(list).getAllByRole("listitem")).toHaveLength(20);
  await user.click(screen.getByRole("button", { name: "Show 3 more" }));
  expect(within(list).getAllByRole("listitem")).toHaveLength(23);
});

test("the form waits until it has both, saves once however often it is pressed, and its message holds no value", async () => {
  const user = userEvent.setup();
  let answer: (() => void) | undefined;
  const calls = show([WIFI], { "POST passwords": () => new Promise((done) => (answer = () => done({ changeset: "CS-1" }))) });
  await user.click(await screen.findByRole("button", { name: "Remember a password or code" }));
  const form = await screen.findByRole("dialog", { name: "Remember a password or code" });
  expect(within(form).getByRole("textbox", { name: "What it is for" })).toHaveFocus();
  const save = within(form).getByRole("button", { name: "Remember it" });
  expect(form).toHaveTextContent("Say what it is for.");
  await user.type(within(form).getByRole("textbox", { name: "What it is for" }), "Netflix");
  expect(form).toHaveTextContent("Type the password or code.");
  await user.type(within(form).getByRole("textbox", { name: "The password or code" }), `${VALUE}{Enter}{Enter}`);
  await user.click(save);
  expect(sent(calls, "POST passwords")).toEqual([{ name: "Netflix", value: VALUE }]);
  await act(async () => answer?.());
  expect(await screen.findByText("Remembered: Netflix.")).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent(VALUE);
});

test("a refusal and a lost connection leave the form open with what was typed", async () => {
  const user = userEvent.setup();
  let offline = true;
  show([WIFI], {
    "POST passwords": () => {
      if (offline) throw new TypeError("Failed to fetch");
      return new Refuse(409, "That is too short to be told apart.");
    },
  });
  await user.click(await screen.findByRole("button", { name: "Remember a password or code" }));
  const form = await screen.findByRole("dialog", { name: "Remember a password or code" });
  await user.type(within(form).getByRole("textbox", { name: "What it is for" }), "Netflix");
  await user.type(within(form).getByRole("textbox", { name: "The password or code" }), "a");
  await user.click(within(form).getByRole("button", { name: "Remember it" }));
  expect(await within(form).findByRole("alert")).not.toHaveTextContent("Failed to fetch");
  offline = false;
  await user.click(within(form).getByRole("button", { name: "Remember it" }));
  await waitFor(() => expect(within(form).getByRole("alert")).toHaveTextContent("too short"));
  expect(within(form).getByRole("textbox", { name: "The password or code" })).toHaveValue("a");
});

function Picking(props: { texts: string[] }) {
  const remember = useRememberPassword();
  return (
    <>
      <button onClick={() => remember.open({ how: "picked", record: { kind: "note", id: "NOTE-1" }, texts: props.texts })}>open</button>
      {remember.form}
    </>
  );
}

test("the words of something kept are picked, never typed, and several count as one", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "POST passwords": () => ({ changeset: "CS-1" }) });
  renderApp(<Picking texts={["The wifi: blue river stone.", "Call Ana"]} />);
  await user.click(screen.getByText("open"));
  const form = await screen.findByRole("dialog");
  expect(within(form).queryByRole("textbox", { name: "The password or code" })).toBeNull();
  await user.type(within(form).getByRole("textbox", { name: "What it is for" }), "Studio wifi");
  await user.click(within(form).getByRole("button", { name: "blue" }));
  await user.click(within(form).getByRole("button", { name: "stone" }));
  expect(within(form).getByRole("button", { name: "river" })).toHaveAttribute("aria-pressed", "true");
  expect(form).toHaveTextContent(`The password or code: ${VALUE}`);
  await user.click(within(form).getByRole("button", { name: "Remember it" }));
  await waitFor(() => expect(sent(calls, "POST passwords")).toEqual([{ name: "Studio wifi", value: VALUE, record: { kind: "note", id: "NOTE-1" } }]));
});

test("a very long text offers its first words, and the rest at a press", async () => {
  const user = userEvent.setup();
  fakeApi({});
  renderApp(<Picking texts={[Array.from({ length: 400 }, (_, i) => `w${i}`).join(" ")]} />);
  await user.click(screen.getByText("open"));
  await user.click(await screen.findByRole("button", { name: "Show 250 more words" }));
  expect(screen.getByRole("button", { name: "w399" })).toBeInTheDocument();
});

test("the form opened over another one never sends that one", async () => {
  const user = userEvent.setup();
  const under = vi.fn((e: { preventDefault: () => void }) => e.preventDefault());
  fakeApi({ "POST passwords": () => ({ changeset: "CS-1" }) });
  renderApp(
    <form onSubmit={under}>
      <RememberPasswordButton />
    </form>,
  );
  await user.click(screen.getByRole("button", { name: "Remember a password or code" }));
  await user.type(await screen.findByRole("textbox", { name: "What it is for" }), "Netflix");
  await user.type(screen.getByRole("textbox", { name: "The password or code" }), VALUE);
  await user.click(screen.getByRole("button", { name: "Remember it" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(under).not.toHaveBeenCalled();
});

test("the texts of a record are its words and its notes, and nothing else", () => {
  expect(textsOf({ text: "Fix the gate", notes: [{ text: "The code is on the board", at: "2026" }], owners: ["PER-1"] })).toEqual(["Fix the gate", "The code is on the board"]);
  expect(textsOf({ text: "A fact", notes: null })).toEqual(["A fact"]);
});
