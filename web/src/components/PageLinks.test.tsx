import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeSettings, settingItem } from "../lib/settings-fixtures";
import { Refuse, fakeApi, renderApp } from "../test-utils";
import { PageLinks, middleCut, webAddress } from "./PageLinks";

// The list of the person's quick links, in Settings → Quick links (design 7.9): a name and a web address each, saved as it is
// made with Undo. The header shows them (HeaderLinks.test.tsx).

/** Made-up addresses are built from this, so no address is written out whole. */
const WEB = "https" + "://";
const PLAIN = "http" + "://";
const board = { name: "Planning board", address: `${WEB}boards.example.org/plan` };
const schedule = { name: "Team schedule", address: `${WEB}schedule.example.org/team` };

const item = (value: unknown): S["SettingItem"] => ({
  key: "ui.links",
  file: "ui",
  group: "ui",
  description: "Links to your own pages.",
  type: "other",
  options: [],
  value,
  default: [],
  source: "file",
  locked: false,
  basic: false,
  editable: true,
});

function show(initial: unknown, extra: Record<string, (body: unknown) => unknown> = {}) {
  let current = initial;
  let n = 1;
  const calls = fakeApi({
    "GET settings": () => ({ fingerprint: `fp-${n}`, items: [item(current)] }),
    "POST settings": (body) => {
      const sent = body as S["SettingsSave"];
      const before = current;
      current = (sent.changes as Record<string, unknown>)["ui.links"];
      n += 1;
      return { changes: [{ key: "ui.links", before, after: current, was_default: false, is_default: false }], fingerprint: `fp-${n}`, needs_restart: false };
    },
    ...extra,
  });
  renderApp(<PageLinks />);
  return calls;
}

const sent = (calls: ReturnType<typeof fakeApi>) => calls.filter((c) => c.route === "POST settings").map((c) => (c.body as S["SettingsSave"]).changes);

test("each saved link is a row with its name and address and a way to remove it", async () => {
  show([board, schedule]);
  const list = await screen.findByRole("list", { name: "Quick links" });
  const rows = within(list).getAllByRole("listitem");
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent("Planning board");
  expect(rows[0]).toHaveTextContent(board.address);
  expect(within(rows[1]).getByRole("button", { name: "Remove Team schedule" })).toBeInTheDocument();
});

test("a page is added from a name and an address, saved at once with Undo", async () => {
  const user = userEvent.setup();
  const calls = show([board]);
  const name = await screen.findByRole("textbox", { name: "Name" });
  await user.type(name, "Team schedule");
  await user.type(screen.getByRole("textbox", { name: "Address" }), schedule.address);
  await user.click(screen.getByRole("button", { name: "Add this link" }));
  await waitFor(() => expect(sent(calls)).toEqual([{ "ui.links": [board, schedule] }]));
  expect(await screen.findByText(/Team schedule added to your quick links/)).toBeInTheDocument();
  // The form is empty again and the new row is there.
  expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("");
  expect(await screen.findByText(schedule.address)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(sent(calls).pop()).toEqual({ "ui.links": [board] }));
});

test("removing a page saves at once with Undo, and leaves the others", async () => {
  const user = userEvent.setup();
  const calls = show([board, schedule]);
  await user.click(await screen.findByRole("button", { name: "Remove Planning board" }));
  await waitFor(() => expect(sent(calls)).toEqual([{ "ui.links": [schedule] }]));
  expect(await screen.findByText(/Planning board removed from your quick links/)).toBeInTheDocument();
  // Undo puts the page back.
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(sent(calls)).toEqual([{ "ui.links": [schedule] }, { "ui.links": [board, schedule] }]));
});

test("an address that is not a web address is told in plain words and nothing is saved", async () => {
  const user = userEvent.setup();
  const calls = show([]);
  await user.type(await screen.findByRole("textbox", { name: "Name" }), "Odd one");
  await user.type(screen.getByRole("textbox", { name: "Address" }), "javascript:alert(1)");
  await user.click(screen.getByRole("button", { name: "Add this link" }));
  expect(await screen.findByText(/isn.t a web address/)).toBeInTheDocument();
  expect(sent(calls)).toEqual([]);
});

test("a name or address left empty keeps the button from saving", async () => {
  const user = userEvent.setup();
  const calls = show([]);
  const add = await screen.findByRole("button", { name: "Add this link" });
  expect(add).toBeDisabled();
  await user.type(screen.getByRole("textbox", { name: "Name" }), "Only a name");
  expect(add).toBeDisabled();
  expect(sent(calls)).toEqual([]);
});

test("a refusal from the server is shown by the form, with what was typed kept", async () => {
  const user = userEvent.setup();
  show([], { "POST settings": () => new Refuse(409, "The settings changed since you opened them. Look again, then save.") });
  await user.type(await screen.findByRole("textbox", { name: "Name" }), "Planning board");
  await user.type(screen.getByRole("textbox", { name: "Address" }), board.address);
  await user.click(screen.getByRole("button", { name: "Add this link" }));
  expect(await screen.findByText(/The settings changed since you opened them/)).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Planning board");
});

test("an address typed without https:// gets it, and one that is not a web address is left to be refused", () => {
  expect(webAddress("example.org/bank")).toBe(`${WEB}example.org/bank`);
  expect(webAddress("  example.org:8080/x ")).toBe(`${WEB}example.org:8080/x`);
  expect(webAddress(`${PLAIN}example.org/a`)).toBe(`${PLAIN}example.org/a`);
  expect(webAddress("javascript:alert(1)")).toBe("javascript:alert(1)");
  expect(webAddress("mailto:me@example.org")).toBe("mailto:me@example.org");
  expect(webAddress("not an address")).toBe("not an address");
});

test("the form adds https:// itself, says where the links appear, shows the name's limit, and the browser's own message never appears", async () => {
  const user = userEvent.setup();
  const calls = show([]);
  expect(await screen.findByText(/shown in the menu under your initials/)).toBeInTheDocument();
  const name = screen.getByRole("textbox", { name: "Name" });
  expect(screen.getByText("0 of 40 characters.")).toBeInTheDocument();
  await user.type(name, "My bank");
  expect(screen.getByText("7 of 40 characters.")).toBeInTheDocument();
  await user.type(screen.getByRole("textbox", { name: "Address" }), "example.org/bank");
  expect(document.querySelector("form")).toHaveAttribute("novalidate");
  await user.click(screen.getByRole("button", { name: "Add this link" }));
  await waitFor(() => expect(sent(calls)).toEqual([{ "ui.links": [{ name: "My bank", address: `${WEB}example.org/bank` }] }]));
});

test("with no link the list says so in one line, and a long address is cut in its middle with the whole one on hover", async () => {
  const empty = show([]);
  expect(await screen.findByText("No quick links yet.")).toBeInTheDocument();
  void empty;
  const long = `${WEB}www.example.com/${"folder/".repeat(12)}page`;
  const cut = middleCut(long);
  expect(cut.length).toBeLessThan(long.length);
  expect(cut.startsWith(`${WEB}www.example.com`)).toBe(true);
  expect(cut.endsWith("page")).toBe(true);
  expect(cut).toContain("…");
  expect(middleCut(`${WEB}example.com/a`)).toBe(`${WEB}example.com/a`);
});

test("text typed while a link's save is still answering stays in the form", async () => {
  const user = userEvent.setup();
  let answer: () => void = () => undefined;
  const held = new Promise<void>((resolve) => (answer = resolve));
  let saved: unknown = [];
  const calls = show([], {
    "POST settings": async (body) => {
      await held;
      saved = ((body as S["SettingsSave"]).changes as Record<string, unknown>)["ui.links"];
      return { changes: [], fingerprint: "fp-2", needs_restart: false };
    },
  });
  await user.type(await screen.findByRole("textbox", { name: "Name" }), "Team schedule");
  await user.type(screen.getByRole("textbox", { name: "Address" }), schedule.address);
  await user.click(screen.getByRole("button", { name: "Add this link" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST settings")).toBe(true));
  await user.clear(screen.getByRole("textbox", { name: "Name" }));
  await user.type(screen.getByRole("textbox", { name: "Name" }), "Next one");
  answer();
  await waitFor(() => expect(saved).toEqual([schedule]));
  await screen.findByText(/Team schedule added to your quick links/);
  expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Next one");
  // The address was not touched, so it is cleared as before.
  expect(screen.getByRole("textbox", { name: "Address" })).toHaveValue("");
});

test("the add row is above the list, and a link's name changed where it stands is one save with Undo (S-1352)", async () => {
  const user = userEvent.setup();
  const calls = show([board, schedule]);
  const list = await screen.findByRole("list", { name: "Quick links" });
  const add = screen.getByRole("button", { name: "Add this link" });
  expect(add.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // One line per link: its name, its address, Remove; no second form is open.
  expect(within(list).queryAllByRole("textbox")).toHaveLength(0);
  await user.click(within(list).getByRole("button", { name: "Change Planning board" }));
  const name = within(list).getByRole("textbox", { name: "Name" });
  expect(name).toHaveValue("Planning board");
  await user.clear(name);
  await user.type(name, "Plan{enter}");
  await waitFor(() => expect(sent(calls)).toEqual([{ "ui.links": [{ ...board, name: "Plan" }, schedule] }]));
  expect(await screen.findByText(/Plan changed in your quick links/)).toBeInTheDocument();
  expect(within(list).queryByRole("textbox")).toBeNull();
});

test("a link changed to another link's address is refused in words, and Escape leaves it as it was (S-1352)", async () => {
  const user = userEvent.setup();
  const calls = show([board, schedule]);
  await user.click(await screen.findByRole("button", { name: "Change Planning board" }));
  const address = screen.getAllByRole("textbox", { name: "Address" }).at(-1)!;
  await user.clear(address);
  await user.type(address, schedule.address);
  await user.keyboard("{enter}");
  expect(await screen.findByText(/already in your quick links, as Team schedule/)).toBeInTheDocument();
  expect(sent(calls)).toEqual([]);
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
});

describe("the list of links is changed, never sent whole from what was drawn (S-2459)", () => {
  const third = { name: "Room plan", address: `${WEB}rooms.example.org/plan` };
  const KEY = "ui.links";
  const start = (value: unknown[], hold?: () => Promise<unknown>) => {
    const calls = fakeSettings([settingItem(KEY, { type: "other", value, default: [] })], {}, hold);
    renderApp(<PageLinks />);
    return calls;
  };

  test("two links removed one after the other are both gone", async () => {
    let answer: () => void = () => undefined;
    const held = new Promise<void>((resolve) => (answer = resolve));
    const calls = start([board, schedule, third], () => held);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Remove Planning board" }));
    await user.click(screen.getByRole("button", { name: "Remove Team schedule" }));
    answer();
    await waitFor(() => expect(calls.value(KEY)).toEqual([third]));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("a link added in another window stays when one is added, changed or removed here", async () => {
    const calls = start([board]);
    const user = userEvent.setup();
    const remove = await screen.findByRole("button", { name: "Remove Planning board" });
    calls.elsewhere(KEY, [third, board]);
    await user.click(remove);
    await waitFor(() => expect(calls.value(KEY)).toEqual([third]));
    calls.elsewhere(KEY, [third, board]);
    await user.type(screen.getByRole("textbox", { name: "Name" }), "Team schedule");
    await user.type(screen.getByRole("textbox", { name: "Address" }), schedule.address);
    await user.click(screen.getByRole("button", { name: "Add this link" }));
    await waitFor(() => expect(calls.value(KEY)).toEqual([third, board, schedule]));
    await user.click(await screen.findByRole("button", { name: "Change Team schedule" }));
    calls.elsewhere(KEY, [third, schedule]);
    const name = within(screen.getByRole("list", { name: "Quick links" })).getByRole("textbox", { name: "Name" });
    await user.clear(name);
    await user.type(name, "Team{enter}");
    await waitFor(() => expect(calls.value(KEY)).toEqual([third, { ...schedule, name: "Team" }]));
  });

  test("a link that another window took out is not put back by a change to it until the person, told of it, saves again", async () => {
    const calls = start([board, schedule]);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Change Planning board" }));
    const field = () => within(screen.getByRole("list", { name: "Quick links" })).getByRole("textbox", { name: "Name" });
    await user.clear(field());
    await user.type(field(), "Plan");
    calls.elsewhere(KEY, [schedule]);
    await user.type(field(), "{enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("This was changed since you opened it.");
    expect(calls.value(KEY)).toEqual([schedule]);
    expect(field()).toHaveValue("Plan");
    // Told of it, the person can still want the link: saving again adds it.
    await user.type(field(), "{enter}");
    await waitFor(() => expect(calls.value(KEY)).toEqual([schedule, { ...board, name: "Plan" }]));
  });
});
