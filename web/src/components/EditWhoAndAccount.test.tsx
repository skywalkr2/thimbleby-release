// Changing who a draft goes to and which account sends it, on its card (S-1443, S-1453), and a forward to several people (S-1462).
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { Act } from "../lib/acts";
import { actFixture, actsAnswer, recipient } from "../lib/acts-fixtures";
import { besidePane, fakeApi, Refuse, renderApp, type Routes } from "../test-utils";
import { FollowUps } from "./FollowUps";

afterEach(() => vi.unstubAllGlobals());

const people = () => [
  { id: "PER-1", name: "Pat Example", is_pm: true, status: "active", how_to_reach: { email: ["pat@example.com"] } },
  { id: "PER-2", name: "Ana Example", is_pm: false, status: "active", how_to_reach: { email: ["ana@example.com"] } },
  { id: "PER-3", name: "Sam Other", is_pm: false, status: "active", how_to_reach: { email: ["sam@example.com"] } },
  { id: "PER-4", name: "No Address", is_pm: false, status: "active", how_to_reach: {} },
];
/** Words put in a box at once, as a paste does, then Enter when asked. */
const write = async (user: ReturnType<typeof userEvent.setup>, area: HTMLElement, words: string, enter = false) => {
  await user.click(area);
  await user.paste(words);
  if (enter) await user.keyboard("{Enter}");
};
const EDIT = "POST acts/XACT-1/edit";

async function editing(act: Act, extra: Routes = {}) {
  besidePane();
  const calls = fakeApi({
    "GET acts": (_b, q) => actsAnswer([act], q),
    "GET followups": () => [],
    "GET people": people,
    [`GET acts/${act.id}/accounts`]: () => ({ accounts: [] }),
    [EDIT]: () => ({ ...act, version: act.version + 1, fingerprint: "fp-2" }),
    ...extra,
  });
  renderApp(<FollowUps />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Edit draft" }));
  const list = await screen.findByRole("list", { name: "Who it goes to" });
  return { calls, user, list, save: () => screen.getByRole("button", { name: /^Save changes/ }), sent: () => calls.filter((c) => c.route === EDIT).map((c) => c.body) };
}

test("the people a draft goes to are lines to add to, drop and set to a copy, and only they are sent", async () => {
  const { user, list, save, sent } = await editing(actFixture({ version: 4 }));
  expect(list).toHaveTextContent("Ana Example (ana@example.com)");
  expect(save()).toBeDisabled(); // nothing changed yet
  // People on file with an address are picked from a list: not the person themselves, not someone with no address, nobody twice.
  await user.selectOptions(screen.getByRole("combobox", { name: "Add someone" }), "PER-3");
  await write(user, screen.getByRole("textbox", { name: "Or type an email address" }), "new.person@example.org", true);
  expect(within(list).getAllByRole("listitem").map((li) => li.querySelector("span")?.textContent)).toEqual(["Ana Example (ana@example.com)", "Sam Other (sam@example.com)", "new.person@example.org"]);
  expect(sent()).toEqual([]); // Enter in the address box added a line and saved nothing
  await user.selectOptions(screen.getByRole("combobox", { name: "To or copy for Sam Other" }), "cc");
  await user.click(screen.getByRole("button", { name: "Remove Ana Example" }));
  await user.click(save());
  await waitFor(() =>
    expect(sent()).toEqual([
      {
        read_version: 4,
        recipients: [
          { person: "PER-3", kind: "email", role: "cc", called_out: false, from_text: false },
          { address: "new.person@example.org", role: "to", called_out: false, from_text: false },
        ],
      },
    ]),
  );
  expect(await screen.findByText("Draft changed. It goes only after your yes.")).toBeInTheDocument();
});

test("someone who stays keeps the address the draft was to", async () => {
  const { user, save, sent } = await editing(actFixture({ recipients: [recipient({ address: "ana.second@example.com" })] }));
  await user.selectOptions(screen.getByRole("combobox", { name: "Add someone" }), "PER-3");
  await user.click(save());
  await waitFor(() => expect(sent()).toHaveLength(1));
  expect(sent()[0]).toMatchObject({ recipients: [{ person: "PER-2", address: "ana.second@example.com", role: "to" }, { person: "PER-3", kind: "email" }] });
});

test("someone whose address on file changed is written to there once removed and added again", async () => {
  const { user, save, sent } = await editing(actFixture({ recipients: [recipient({ address: "ana.old@example.com" })] }));
  await user.click(screen.getByRole("button", { name: "Remove Ana Example" }));
  await user.selectOptions(screen.getByRole("combobox", { name: "Add someone" }), "PER-2");
  expect(screen.getByRole("list", { name: "Who it goes to" })).toHaveTextContent("Ana Example (ana@example.com)");
  await user.click(save());
  await waitFor(() => expect(sent()).toMatchObject([{ recipients: [{ person: "PER-2", kind: "email" }] }]));
});

test("a draft with nobody in To, or with words that aren't an address, waits and says why", async () => {
  const { user, save, sent } = await editing(actFixture());
  await user.selectOptions(screen.getByRole("combobox", { name: "To or copy for Ana Example" }), "cc");
  expect(save()).toBeDisabled();
  expect(screen.getByText("Add someone in To first.")).toBeInTheDocument();
  await user.selectOptions(screen.getByRole("combobox", { name: "To or copy for Ana Example" }), "to");
  await write(user, screen.getByLabelText("Subject"), " again");
  await write(user, screen.getByRole("textbox", { name: "Or type an email address" }), "Sam from work");
  await user.tab();
  expect(await screen.findByText("That isn't one email address.")).toBeInTheDocument();
  expect(save()).toBeDisabled();
  // The address of someone already there is not added twice.
  const address = screen.getByRole("textbox", { name: "Or type an email address" });
  await user.clear(address);
  await write(user, address, "ANA@example.com", true);
  expect(within(screen.getByRole("list", { name: "Who it goes to" })).getAllByRole("listitem")).toHaveLength(1);
  expect(sent()).toEqual([]);
});

test("a Copy draft offers Send from with the accounts that can send, and picking one changes only that", async () => {
  const act = actFixture({ channel: "copy", channel_label: "Copy" });
  const { user, save, sent } = await editing(act, { "GET acts/XACT-1/accounts": () => ({ accounts: [{ id: "mailbox:work", label: "Work mail", acting: true }] }) });
  const from = await screen.findByRole("combobox", { name: "Send from" });
  expect(from).toHaveTextContent("Copy it and send it yourself");
  await user.selectOptions(from, "mailbox:work");
  await user.click(save());
  await waitFor(() => expect(sent()).toEqual([{ read_version: 1, account: "mailbox:work" }]));
});

test("with no other account to send from there is no list for one", async () => {
  const { list } = await editing(actFixture({ account: "mailbox:work", account_label: "Work mail" }), { "GET acts/XACT-1/accounts": () => ({ accounts: [{ id: "mailbox:work", label: "Work mail", acting: true }] }) });
  expect(list).toBeInTheDocument();
  expect(screen.queryByRole("combobox", { name: "Send from" })).toBeNull();
});

test("someone not on file is said once, by their address, where the message is checked", async () => {
  await editing(actFixture({ recipients: [recipient(), recipient({ key: "new@example.org", person: null, name: "new@example.org", address: "new@example.org", role: "cc", reasons: ["outside"] })] }));
  expect(screen.getByText("Copy: new@example.org")).toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: "I know about new@example.org" })).toBeInTheDocument();
});

test("a change the server refuses says why and keeps the form with what was typed", async () => {
  const { user, save } = await editing(actFixture(), { [EDIT]: () => new Refuse(409, "This changed since you opened it.") });
  await write(user, screen.getByLabelText("Subject"), " again");
  await user.click(save());
  expect(await screen.findByText(/This changed since you opened it\./)).toBeInTheDocument();
  expect(screen.getByLabelText("Subject")).toHaveValue("The proofs again");
});
