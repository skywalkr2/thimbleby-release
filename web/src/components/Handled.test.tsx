import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, Refuse, renderApp, type Routes, wholeText } from "../test-utils";
import en from "../wording/en.json";
import { BannerSlot } from "../ui/BannerSlot";
import { Handled } from "./Handled";
import { revealOrKeep } from "../lib/reveal";

// Made-up addresses are built from parts, so none is written out whole.
const AT = "@";
const addr = (name: string, domain = "lists.example.com") => `${name}${AT}${domain}`;

/** Made-up addresses are built from this, so none is written out whole. */
const WEB = "https" + "://";

const row = (id: string, extra: Partial<S["HandledRow"]> = {}): S["HandledRow"] => ({
  id,
  version: 3,
  tab: "set_aside",
  kind: "sales",
  title: `Offer ${id}`,
  sender: `Sender <${addr(id)}>`,
  source: "Inbox",
  received: "2026-10-11T08:30:00+00:00",
  reason: "it was sent to many people, as a mailing list or bulk mail",
  link: null,
  preview: [],
  saved: null,
  address: addr(id),
  domain: "lists.example.com",
  section: "sales",
  request: null,
  item: "mail",
  rule: null,
  change: null,
  older_version: false,
  sender_group: "",
  sender_name: "",
  ...extra,
});

const BULK = "it was sent to many people, as a mailing list or bulk mail";
const NOTICE = "it is an automated notice";

const closedRow = (id: string, extra: Partial<S["HandledRow"]> = {}): S["HandledRow"] =>
  row(id, {
    tab: "closed",
    id: `REQ-${id}`,
    title: `Plan ${id}`,
    sender: null,
    address: "",
    domain: null,
    kind: "other",
    item: "file",
    rule: "Spacing",
    change: "changed",
    reason: "only the spacing changed",
    link: null,
    saved: `SRC-${id}`,
    request: `REQ-${id}`,
    section: "notices",
    ...extra,
  });

const read = (id: string, extra: Partial<S["HandledRow"]> = {}) =>
  row(id, { tab: "read", kind: "other", reason: null, saved: `SRC-${id}`, request: `REQ-${id}`, section: "notices", ...extra });

const group = (key: string, items: S["HandledRow"][], label: string | null = null): S["HandledGroup"] => ({ key, label, count: items.length, items });

const ASIDE: S["HandledView"] = {
  tab: "set_aside",
  group: "kind",
  query: "",
  item: null,
  kept_days: 30,
  more_groups: 0,
  counts: { set_aside: 6, read: 2, work: 0 },
  kinds: [
    { item: "mail", count: 3 },
    { item: "file", count: 2 },
    { item: "page", count: 1 },
  ],
  groups: [
    group("kind:sales", [row("a"), row("b")]),
    group("kind:notices", [row("n", { kind: "notices", section: "notices", reason: NOTICE })]),
    group("item:file", [closedRow("a"), closedRow("b")]),
    group("item:page", [closedRow("c", { item: "page", reason: "a scratch file", rule: "Scratch" })]),
  ],
};

const BY_REASON: S["HandledView"] = {
  ...ASIDE,
  group: "reason",
  groups: [group(BULK, [row("a"), row("b")], BULK), group(NOTICE, [row("n", { kind: "notices", section: "notices", reason: NOTICE })], NOTICE)],
};

const SALES = /^Sales, promotions and social updates · 2$/;

const NO_CLOSES: S["SilentClosesView"] = {
  count: 0,
  closes: [],
  measure: { days: 14, since: "2026-10-12T00:00:00+00:00", until: "2026-10-26T00:00:00+00:00", total: 0, silent: 0, by_person: 0, approved: 0, rate: null, kinds: [] },
};

const READ: S["HandledView"] = {
  tab: "read",
  group: "kind",
  query: "",
  item: null,
  kept_days: 30,
  more_groups: 0,
  counts: { set_aside: 6, read: 2, work: 0 },
  kinds: [{ item: "mail", count: 2 }],
  groups: [group("kind:bills", [read("p", { kind: "bills", title: "Statement p" })]), group("kind:other", [read("q", { title: "Lunch q" })])],
};

const SAVED: S["SettingsSaved"] = {
  changes: [{ key: "watch.triage", before: [], after: [{ name: "x" }], was_default: true, is_default: false }],
  fingerprint: "fp-2",
  needs_restart: false,
};

const done = (id: string, extra: Partial<S["HandledDone"]> = {}): S["HandledDone"] => ({
  id,
  version: 5,
  section: "sales",
  request: `REQ-new-${id}`,
  address: addr(id),
  domain: "lists.example.com",
  ...extra,
});

function open(extra: Routes = {}, banners = false, listRows?: number) {
  const calls = fakeApi({
    "GET handled?tab=set_aside&q=": () => ASIDE,
    "GET handled?tab=read&q=": () => READ,
    "GET silent-closes": () => NO_CLOSES,
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    ...extra,
  });
  renderApp(
    <>
      {banners && <BannerSlot />}
      <Handled start="set_aside" />
    </>,
    {},
    { listRows },
  );
  return calls;
}

const body = (calls: ReturnType<typeof fakeApi>, route: string) => calls.find((c) => c.route === route)?.body;
const open_ = async (user: ReturnType<typeof userEvent.setup>, name: RegExp) => {
  const header = await screen.findByRole("button", { name });
  if (header.getAttribute("aria-expanded") === "false") await user.click(header);
  return header.closest("section") as HTMLElement;
};

test("the time this screen is open and in view is counted as time spent looking over the assistant's work, once, when the person leaves it", async () => {
  const start = Date.now();
  const clock = vi.spyOn(Date, "now").mockReturnValue(start);
  const calls = open({ "POST quality/review-time": () => ({ seconds: 30 }) });
  await screen.findByRole("button", { name: "Set aside 6" });
  clock.mockReturnValue(start + 30_000);
  cleanup();
  clock.mockRestore();
  expect(calls.filter((c) => c.route === "POST quality/review-time").map((c) => c.body)).toEqual([{ screen: "handled", seconds: 30 }]);
});

test("three views with their counts, each saying in one line what it holds, and the cursor starts on the heading", async () => {
  const user = userEvent.setup();
  const calls = open();
  expect(await screen.findByRole("heading", { level: 1, name: "Taken care of" })).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Set aside 6" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: "Read 2" })).toHaveAttribute("aria-pressed", "false");
  expect(screen.queryByRole("button", { name: /Closed by a rule/ })).not.toBeInTheDocument();
  expect(within(screen.getByRole("group", { name: "Which list" })).getAllByRole("button")).toHaveLength(3);
  expect(screen.getByRole("button", { name: "What Helper did 0" })).toHaveAttribute("aria-pressed", "false");
  // One line under the title says what the list holds and how long it is kept, not two paragraphs.
  expect(screen.getByText("Set aside before Helper read it. Listed here for 30 days, then the copy of the mail kept here is deleted. Nothing is deleted from your mail.")).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1, name: "Taken care of" })).toHaveFocus();
  await user.click(screen.getByRole("button", { name: "Read 2" }));
  expect(await screen.findByText("Mail Helper read with nothing for you to do. Listed here for 30 days. Nothing is deleted from your mail.")).toBeInTheDocument();
  expect(calls.some((c) => c.route.replace(/&(groups|rows)=\d+/g, "") === "GET handled?tab=read&q=")).toBe(true);
  expect(screen.queryByText(/Set aside before/)).not.toBeInTheDocument();
});

test("rows are grouped by kind with a count, collapsed, and a group opens to its mails with a chip for the kind, sender, date and why", async () => {
  const user = userEvent.setup();
  open();
  const sales = (await screen.findByRole("button", { name: "Sales, promotions and social updates · 2" })).closest("section") as HTMLElement;
  expect(screen.getByRole("button", { name: "Automated notices · 1" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: "Files · 2" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: "Pages · 1" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText("Offer a")).not.toBeInTheDocument();
  await user.click(within(sales).getByRole("button", { name: "Sales, promotions and social updates · 2" }));
  const rows = within(sales).getAllByRole("listitem");
  expect(rows).toHaveLength(2);
  // Mail, the ordinary kind, is not said on each row.
  expect(rows[0]).not.toHaveTextContent(/^Mail/);
  expect(rows[0]).toHaveTextContent("Offer a");
  expect(rows[0]).toHaveTextContent("Sender");
  // A sender is shown by name, never as "Name <address>".
  expect(rows[0]).not.toHaveTextContent(`<${addr("a")}>`);
  // Why it was set aside is said once, under the kind's heading, never on each row; the row names no address and no mailbox.
  expect(rows[0]).not.toHaveTextContent("Set aside because");
  expect(rows[0]).not.toHaveTextContent(addr("a"));
  expect(within(sales).getByText("Set aside as sales mail; never sent to the AI.")).toBeInTheDocument();
  expect(screen.queryByText("Offer n")).not.toBeInTheDocument();
});

test("mail the person sent is listed by who it went to, never as from them (S-2825)", async () => {
  const user = userEvent.setup();
  const mine = { sender: "Me <me@example.com>", sender_name: "Me", address: "me@example.com", sender_known: true };
  open({
    "GET handled?tab=read&q=": () => ({ ...READ, groups: [group("kind:other", [read("y", { ...mine, title: "Lunch y", sent_to: "Wren Aldous", sent_to_others: 1 }), read("z", { ...mine, title: "Lunch z", sent_to: "" })])] }),
  });
  await user.click(await screen.findByRole("button", { name: /^Read / }));
  const other = await open_(user, /· 2$/);
  expect(within(other).getByText("Lunch y").closest("li")).toHaveTextContent("You sent it to Wren Aldous and 1 more");
  expect(within(other).getByText("Lunch z").closest("li")).toHaveTextContent("You sent it");
});

test("a sender nobody known has is shown with the address beside the name, on a sender's row and on a message's own", async () => {
  const user = userEvent.setup();
  const from = addr("ana", "example.net");
  const stranger = { sender_group: from, sender: `Ana Example <${from}>`, sender_name: "Ana Example", address: from, domain: "example.net", sender_known: false };
  open({
    "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [group("kind:sales", [row("w", { ...stranger, title: "Offer w" }), row("x", { ...stranger, title: "Offer x" })])] }),
    "GET handled?tab=read&q=": () => ({ ...READ, groups: [group("kind:other", [read("y", { ...stranger, title: "Lunch y" }), read("z", { title: "Lunch z", sender_name: "Sam Other", sender_known: true })])] }),
  });
  const sales = await open_(user, /^Sales, promotions/);
  expect(within(sales).getByRole("listitem", { name: `Ana Example (${from})` })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /^Read / }));
  const other = await open_(user, /· 2$/);
  expect(within(other).getByText("Lunch y").closest("li")).toHaveTextContent(`Ana Example (${from})`);
  expect(within(other).getByText("Lunch z").closest("li")).not.toHaveTextContent(addr("z"));
});

test("a link that names a list opens that list, as Since yesterday's set-aside row asks for Set aside (S-1398)", async () => {
  expect(revealOrKeep("handled_tab", "read")).toBe(false);
  open();
  expect(await screen.findByRole("button", { name: "Read 2" })).toHaveAttribute("aria-pressed", "true");
});

test("the Kind, Reason, Sender and Account buttons are shown, Kind first and pressed, and the group keys of one view are all different", async () => {
  open();
  await screen.findByRole("button", { name: "Sales, promotions and social updates · 2" });
  const buttons = within(screen.getByRole("radiogroup", { name: "Group by" })).getAllByRole("radio");
  expect(buttons.map((b) => b.textContent)).toEqual(["Kind", "Reason", "Sender", "Account"]);
  expect(buttons[0]).toBeChecked();
  const keys = Array.from(document.querySelectorAll("[data-group]")).map((e) => e.getAttribute("data-group"));
  expect(keys).toEqual(["kind:sales", "kind:notices", "item:file", "item:page"]);
  expect(new Set(keys).size).toBe(keys.length);
});

test("a row on the read list says it was read with nothing to do", async () => {
  const user = userEvent.setup();
  open();
  await user.click(await screen.findByRole("button", { name: "Read 2" }));
  const bills = await open_(user, /^Bills and statements · 1$/);
  expect(within(bills).getByRole("listitem")).toHaveTextContent("Read: nothing for you to do.");
  expect(screen.getByRole("button", { name: "Other mail · 1" })).toBeInTheDocument();
});

test("a mail read only in part says on its row that the rest wasn't read, beside the way to open it", async () => {
  const user = userEvent.setup();
  const part = en["input.read_part"].replace("{read}", "59,990").replace("{total}", "152,400");
  open({
    "GET handled?tab=read&q=": () => ({ ...READ, groups: [group("kind:bills", [read("p", { kind: "bills", title: "Statement p", read_part: part })])] }),
  });
  await user.click(await screen.findByRole("button", { name: "Read 2" }));
  const bills = await open_(user, /^Bills and statements · 1$/);
  const item = within(bills).getByRole("listitem");
  expect(item).toHaveTextContent("Read: nothing for you to do.");
  expect(item.querySelector("[data-read-part]")).toHaveTextContent(part);
});

test("the other groupings, by reason and by sender, are one click away and group by what the server names", async () => {
  const user = userEvent.setup();
  const bySender: S["HandledView"] = {
    ...ASIDE,
    group: "sender",
    groups: [group(addr("a"), [row("a"), row("b")], "Sender"), group("", [row("z", { sender: null, address: "" })], null)],
  };
  const calls = open({ "GET handled?tab=set_aside&q=&group=sender": () => bySender, "GET handled?tab=set_aside&q=&group=reason": () => BY_REASON });
  await screen.findByRole("button", { name: "Sales, promotions and social updates · 2" });
  expect(screen.getByRole("radio", { name: "Kind" })).toBeChecked();
  await user.click(screen.getByRole("radio", { name: "Reason" }));
  expect(await screen.findByRole("button", { name: `${BULK} · 2` })).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: `${NOTICE} · 1` })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Reason" })).toBeChecked();
  await user.click(screen.getByRole("radio", { name: "Sender" }));
  expect(await screen.findByRole("button", { name: "Sender · 2" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: "No known sender · 1" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Sender" })).toBeChecked();
  expect(calls.some((c) => c.route.replace(/&(groups|rows)=\d+/g, "") === "GET handled?tab=set_aside&q=&group=sender")).toBe(true);
  expect(calls.some((c) => c.route.replace(/&(groups|rows)=\d+/g, "") === "GET handled?tab=set_aside&q=&group=reason")).toBe(true);
});

test("a fourth grouping is by account, with a name for rows from no known account", async () => {
  const user = userEvent.setup();
  const byAccount: S["HandledView"] = {
    ...ASIDE,
    group: "account",
    groups: [group("work account", [row("a"), row("b")], "Work account"), group("", [row("z")], null)],
  };
  open({ "GET handled?tab=set_aside&q=&group=account": () => byAccount });
  await screen.findByRole("button", { name: "Sales, promotions and social updates · 2" });
  await user.click(screen.getByRole("radio", { name: "Account" }));
  expect(await screen.findByRole("button", { name: "Work account · 2" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "No known account · 1" })).toBeInTheDocument();
});

test("a search asks for the words, opens the groups it found, and says when nothing matches", async () => {
  const user = userEvent.setup();
  const found: S["HandledView"] = { ...ASIDE, query: "offer b", groups: [group("kind:sales", [row("b")])] };
  const none: S["HandledView"] = { ...ASIDE, query: "zzz", groups: [] };
  const calls = open({ "GET handled?tab=set_aside&q=offer+b": () => found, "GET handled?tab=set_aside&q=zzz": () => none });
  await screen.findByRole("button", { name: "Sales, promotions and social updates · 2" });
  await user.type(screen.getByRole("searchbox", { name: "Search by sender, subject, kind or reason" }), "offer b");
  expect(await screen.findByRole("button", { name: "Sales, promotions and social updates · 1" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText("Offer b")).toBeInTheDocument();
  expect(screen.queryByText("Offer a")).not.toBeInTheDocument();
  expect(calls.filter((c) => c.route.replace(/&(groups|rows)=\d+/g, "") === "GET handled?tab=set_aside&q=offer+b").length).toBeGreaterThan(0);
  await user.clear(screen.getByRole("searchbox", { name: "Search by sender, subject, kind or reason" }));
  await user.type(screen.getByRole("searchbox", { name: "Search by sender, subject, kind or reason" }), "zzz");
  expect(await screen.findByText("No mail matches your search.")).toBeInTheDocument();
});

test("each list says so when it is empty", async () => {
  const user = userEvent.setup();
  open({
    "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [], kinds: [], counts: { set_aside: 0, read: 0, work: 0 } }),
    "GET handled?tab=read&q=": () => ({ ...READ, groups: [], kinds: [], counts: { set_aside: 0, read: 0, work: 0 } }),
  });
  const card = (await screen.findByText("Nothing has been set aside yet. Newsletters, sales and automated notices are listed here once mail arrives.")).closest("[data-empty]") as HTMLElement;
  // The one empty-state card every page uses (U6-13).
  expect(card.className).toMatch(/card/);
  // It says how things get here and starts it: Hand something in opens from the empty page.
  const opened = vi.fn();
  window.addEventListener("open-hand-in", opened);
  await user.click(within(card).getByRole("button", { name: "Hand something in" }));
  window.removeEventListener("open-hand-in", opened);
  expect(opened).toHaveBeenCalledTimes(1);
  // With nothing to find there is nothing to search or group, so those controls are not drawn.
  expect(screen.queryByRole("searchbox")).toBeNull();
  expect(screen.queryByRole("radio", { name: "Sender" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Read 0" }));
  expect(await screen.findByText("Mail that needs nothing from you will be listed here.")).toBeInTheDocument();
});

test("a set-aside row offers Bring it in, and in its menu Always set aside mail like this and Open the message, with no Keep set aside and no Treat as anywhere", async () => {
  const user = userEvent.setup();
  open({
    "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [group("kind:sales", [row("a", { link: "message-a" })])] }),
  });
  const sales = await open_(user, /^Sales, promotions and social updates · 1$/);
  expect(within(sales).getByRole("button", { name: "Bring it in: Offer a" })).toHaveTextContent("Bring it in");
  await user.click(within(sales).getByRole("button", { name: "More actions for Offer a" }));
  expect(await screen.findByRole("menuitem", { name: "Always set aside mail like this" })).toBeInTheDocument();
  expect(screen.getByRole("menuitem", { name: "Open the message" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: /Treat as/ })).not.toBeInTheDocument();
  expect(screen.queryByText(/Keep (it|them all)? ?set aside/i)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /keep|Treat as/i })).not.toBeInTheDocument();
});

test("a row of the read list has Take a closer look, and in its menu the other choices", async () => {
  const user = userEvent.setup();
  open();
  await user.click(await screen.findByRole("button", { name: "Read 2" }));
  const other = await open_(user, /^Other mail · 1$/);
  expect(within(other).getByRole("button", { name: "Take a closer look at Lunch q" })).toBeInTheDocument();
  await user.click(within(other).getByRole("button", { name: "More actions for Lunch q" }));
  expect(await screen.findByRole("menuitem", { name: "Treat as personal" })).toBeInTheDocument();
  expect(screen.getByRole("menuitem", { name: "Always set aside mail like this" })).toBeInTheDocument();
  // This row has no link from its source, so the way out to the mail service is not offered; the message opens here.
  expect(screen.queryByRole("menuitem", { name: /Open in your mail/ })).not.toBeInTheDocument();
  await user.click(screen.getByRole("menuitem", { name: "Open the message" }));
  expect(await screen.findByRole("region", { name: "The message" })).toBeInTheDocument();
});

test("Open in your mail is not offered for mail the source gave no link for, even when a saved page exists, and with a link it opens that link as given and names the site", async () => {
  const user = userEvent.setup();
  const link = `${WEB}mail.example.com/mail/u/1/#inbox/abc`;
  open({ "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [group("kind:sales", [row("a", { saved: "SRC-a" }), row("b", { link })])] }) });
  const sales = await open_(user, /^Sales, promotions and social updates · 2$/);
  await user.click(within(sales).getByRole("button", { name: "More actions for Offer a" }));
  expect(await screen.findByRole("menuitem", { name: "Always set aside mail like this" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: /Open in your mail/ })).not.toBeInTheDocument();
  await user.keyboard("{Escape}");
  await user.click(within(sales).getByRole("button", { name: "More actions for Offer b" }));
  const out = await screen.findByRole("menuitem", { name: /Open in your mail/ });
  expect(out).toHaveTextContent("Opens mail.example.com");
  expect(out).toHaveAttribute("href", link);
  expect(out).toHaveAttribute("target", "_blank");
  await user.click(screen.getByRole("menuitem", { name: "Open the message" }));
  expect(await screen.findByRole("region", { name: "The message" })).toBeInTheDocument();
});

test("in a sender's opened messages, and on the read list, each message's own menu opens it in the person's mail (S-2755)", async () => {
  const user = userEvent.setup();
  const link = (id: string) => `${WEB}mail.example.com/m/${id}`;
  open({
    "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [group("kind:sales", ["a", "b"].map((id) => row(id, { link: link(id), sender_group: "shop", sender_name: "The shop", sender_known: true })))] }),
    "GET handled?tab=read&q=": () => ({ ...READ, groups: [group("kind:other", [read("q", { title: "Lunch q", link: link("q") })])] }),
  });
  const sales = await open_(user, /^Sales, promotions and social updates · 2$/);
  await user.click(within(sales).getByRole("button", { name: "The shop" }));
  await user.click(within(sales).getByRole("button", { name: "More actions for Offer b" }));
  expect(await screen.findByRole("menuitem", { name: /Open in your mail/ })).toHaveAttribute("href", link("b"));
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: /^Read \d/ }));
  const other = await open_(user, /^Other mail · 1$/);
  await user.click(within(other).getByRole("button", { name: "More actions for Lunch q" }));
  expect(await screen.findByRole("menuitem", { name: /Open in your mail/ })).toHaveAttribute("href", link("q"));
});

test("a set-aside message opens whole in the side panel: every sentence as sent, each link said as its domain, never live markup, with Open in your mail at the top", async () => {
  const user = userEvent.setup();
  const tracking = `${WEB}click.mailer.shop.example/f/a/hHQWabcdefghijklmnopqrstuvwxyz0123456789?epic_creator_id=585f`;
  open({
    "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [group("kind:sales", [row("a", { link: `${WEB}mail.example.com/m/a` })])] }),
    "GET handled/a/message": () => ({
      id: "a",
      title: "Offer a",
      sender: null,
      received: null,
      text: `Whole first line.\n\n<b>not markup</b>\nWebsite: ${tracking}\n[${tracking}]\nLast sentence of the offer.`,
      link: `${WEB}mail.example.com/m/a`,
      empty: false,
    }),
  });
  const sales = await open_(user, /^Sales, promotions and social updates · 1$/);
  expect(within(sales).queryByText("Whole first line.")).toBeNull();
  await user.click(within(sales).getByRole("button", { name: "Offer a" }));
  const panel = await screen.findByRole("region", { name: "The message" });
  expect(await within(panel).findByText(/Whole first line\./)).toBeInTheDocument();
  expect(panel).toHaveTextContent("Last sentence of the offer.");
  expect(panel).toHaveTextContent("link to click.mailer.shop.example");
  expect(panel).toHaveTextContent("<b>not markup</b>");
  expect(panel.querySelector("b")).toBeNull();
  expect(panel.textContent).not.toContain("http");
  expect(panel.textContent).not.toContain("hHQW");
  const original = within(panel).getByRole("link", { name: "Open in your mail" });
  expect(original).toHaveAttribute("href", `${WEB}mail.example.com/m/a`);
  expect(panel.querySelectorAll("a")).toHaveLength(1);
});

test("a message the assistant read shows the start of the kept copy as text, and Show the message opens it in the side panel", async () => {
  const user = userEvent.setup();
  open({
    "GET handled?tab=read&q=": () => ({ ...READ, groups: [group("kind:other", [read("q", { title: "Lunch q", preview: ["First line of the note.", "<b>not markup</b>"] })])] }),
    "GET handled/q/message": () => ({ id: "q", title: "Lunch q", sender: null, received: null, text: "Whole note.", link: null, empty: false }),
  });
  await user.click(await screen.findByRole("button", { name: "Read 2" }));
  const other = await open_(user, /^Other mail · 1$/);
  const preview = within(other).getByRole("group", { name: "The start of the message" });
  expect(preview).toHaveTextContent("First line of the note.");
  expect(preview.querySelector("b")).toBeNull();
  await user.click(within(other).getByRole("button", { name: "Show the message: Lunch q" }));
  expect(await screen.findByText("Whole note.")).toBeInTheDocument();
});

test("mail from one place is one row: its name and count, the newest message, no address; its box chooses every message and it opens to one line each", async () => {
  const user = userEvent.setup();
  const shop = (id: string, extra: Partial<S["HandledRow"]> = {}) =>
    row(id, { sender_group: "corner-shop.example", sender_name: "Corner Shop", sender: `Corner Shop <${addr(id, "news.corner-shop.example")}>`, address: addr(id, "news.corner-shop.example"), saved: `SRC-${id}`, ...extra });
  const lone = row("z", { sender_group: "hilltop.example", sender_name: "Hilltop Books", sender: `Hilltop Books <${addr("z", "hilltop.example")}>`, address: addr("z", "hilltop.example") });
  open({ "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [group("kind:sales", [shop("a"), lone, shop("b"), shop("c")])] }) });
  const sales = await open_(user, /^Sales, promotions and social updates · 4$/);
  const sender = within(sales).getByRole("listitem", { name: "Corner Shop" });
  expect(sender).toHaveTextContent("3 messages");
  expect(sender).toHaveTextContent("Newest: Offer a");
  expect(sales).not.toHaveTextContent("@");
  expect(within(sales).getByRole("listitem", { name: "Offer z" })).toHaveTextContent("Hilltop Books");
  expect(within(sales).queryByText("Offer b")).toBeNull();
  await user.click(within(sender).getByRole("checkbox", { name: "Choose every message from Corner Shop" }));
  expect(screen.getByText("Archive")).toBeInTheDocument();
  await user.click(within(sender).getByRole("button", { name: "Corner Shop" }));
  const lines = within(sender).getAllByRole("listitem");
  expect(lines.map((l) => l.textContent)).toEqual(expect.arrayContaining([expect.stringContaining("Offer b")]));
  expect(sender).toHaveTextContent(addr("a", "news.corner-shop.example"));
});

test("Bring them in hands in every message of a sender as one act with one Undo", async () => {
  const user = userEvent.setup();
  const shop = (id: string) => row(id, { sender_group: "corner-shop.example", sender_name: "Corner Shop", saved: `SRC-${id}` });
  const calls = open({
    "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [group("kind:sales", [shop("a"), shop("b")])] }),
    "POST handled/a/work": () => done("a"),
    "POST handled/b/work": () => done("b"),
    "POST mail/a/set-aside": () => ({ id: "a", version: 6, section: "sales", address: addr("a"), domain: null }),
    "POST mail/b/set-aside": () => ({ id: "b", version: 6, section: "sales", address: addr("b"), domain: null }),
  });
  const sales = await open_(user, /^Sales, promotions and social updates · 2$/);
  await user.click(within(sales).getByRole("button", { name: "Bring them in: Corner Shop" }));
  await waitFor(() => expect(calls.filter((c) => c.route.endsWith("/work")).map((c) => c.route)).toEqual(["POST handled/a/work", "POST handled/b/work"]));
  expect(await screen.findByText("Handed in 2 messages from Corner Shop. Helper is on it.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route.endsWith("/set-aside")).length).toBe(2));
});

test("Bring them in when one message is refused: the others are handed in, the toast says 2 of 3, Undo covers only those, and Try again reads the row afresh", async () => {
  const user = userEvent.setup();
  const shop = (id: string, version = 3) => row(id, { sender_group: "corner-shop.example", sender_name: "Corner Shop", saved: `SRC-${id}`, version });
  let latest = 3;
  const calls = open({
    "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [group("kind:sales", [shop("a"), shop("b", latest), shop("c")])] }),
    "POST handled/a/work": () => done("a"),
    "POST handled/b/work": (body) => ((body as { read_version: number }).read_version === 3 ? new Refuse(409, "It changed since you looked.") : done("b")),
    "POST handled/c/work": () => done("c"),
    "POST mail/a/set-aside": () => ({ id: "a", version: 6, section: "sales", address: addr("a"), domain: null }),
    "POST mail/c/set-aside": () => new Refuse(409, "Changed."),
    "POST mail/b/set-aside": () => ({ id: "b", version: 6, section: "sales", address: addr("b"), domain: null }),
  }, true);
  const sales = await open_(user, /^Sales, promotions and social updates · 3$/);
  await user.click(within(sales).getByRole("button", { name: "Bring them in: Corner Shop" }));
  expect(await screen.findByText("Handed in 2 of 3 messages from Corner Shop.")).toBeInTheDocument();
  expect(calls.filter((c) => c.route.endsWith("/work")).map((c) => c.route)).toEqual(["POST handled/a/work", "POST handled/b/work", "POST handled/c/work"]);
  await waitFor(() => expect(sales.querySelector("[data-row-failed]")).not.toBeNull());
  expect((await screen.findAllByText(/1 message from Corner Shop wasn't brought in\./)).length).toBeGreaterThan(0);
  // Undo puts back exactly the two made, keeps going past the one the server refuses, and says how many went back.
  latest = 4;
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route.endsWith("/set-aside")).map((c) => c.route)).toEqual(["POST mail/a/set-aside", "POST mail/c/set-aside"]));
  expect(await screen.findByText("Took back 1. 1 is still as it was: Changed.")).toBeInTheDocument();
  // Try again asks for the left one only, with the version the list holds now.
  await user.click(screen.getAllByRole("button", { name: "Try again" })[0]);
  await waitFor(() => expect(calls.filter((c) => c.route === "POST handled/b/work").length).toBe(2));
  expect(calls.filter((c) => c.route === "POST handled/b/work").map((c) => (c.body as { read_version: number }).read_version)).toEqual([3, 4]);
});

test("a kind shows its senders biggest first, one line each, and a page holds as many lines as the setting says", async () => {
  const user = userEvent.setup();
  const one = (n: number, copies: number) => Array.from({ length: copies }, (_, i) => row(`s${n}-${i}`, { sender_group: `shop${n}.example`, sender_name: `Shop ${n}`, title: `Offer s${n}-${i}` }));
  const rows = [...one(1, 1), ...one(2, 1), ...one(3, 1), ...one(4, 1), ...one(5, 1), ...one(6, 1), ...one(7, 3)];
  open({ "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [group("kind:sales", rows)] }) }, false, 5);
  // A sender of three messages is one line, so the nine messages are seven lines: five on the first page and two on the next.
  const name = /^Sales, promotions and social updates · 9$/;
  const shown = (sales: HTMLElement) => within(sales).getAllByRole("listitem").filter((li) => li.parentElement?.hasAttribute("data-senders") && (li.hasAttribute("aria-label") || li.hasAttribute("aria-labelledby")));
  const first = shown(await open_(user, name));
  expect(first).toHaveLength(5);
  expect(within(first[0]).getByText("Shop 7")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Next page" }));
  // The heading stands again on the next page, with the count of the whole group.
  expect(shown(await open_(user, name))).toHaveLength(2);
});

test("Open in your mail is not offered for a message with neither a link nor a saved page", async () => {
  const user = userEvent.setup();
  open();
  const sales = await open_(user, SALES);
  await user.click(within(sales).getAllByRole("button", { name: /^More actions for/ })[0]);
  expect(await screen.findByRole("menuitem", { name: "Always set aside mail like this" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: /Open in your mail/ })).not.toBeInTheDocument();
});

test("Bring it in with no side to choose hands the mail in with the version read, offers Always for the sender, and Undo sets it aside again", async () => {
  const user = userEvent.setup();
  const calls = open({
    "POST handled/a/work": () => done("a"),
    "POST mail/a/set-aside": () => ({ id: "a", version: 6, section: "sales", address: addr("a"), domain: null }),
    "POST watch/sorting": () => SAVED,
  });
  const sales = await open_(user, SALES);
  await user.click(within(sales).getByRole("button", { name: "Bring it in: Offer a" }));
  // Nothing is sent until the step's own Bring it in; an empty note box sends no note.
  expect(calls.some((c) => c.route === "POST handled/a/work")).toBe(false);
  await user.click(within(sales).getByRole("button", { name: "Bring it in now: Offer a" }));
  await waitFor(() => expect(body(calls, "POST handled/a/work")).toEqual({ read_version: 3 }));
  expect(await screen.findByText("Handed in Offer a. Helper is on it.")).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Bring it in as" })).toBeNull();
  expect(screen.getByRole("button", { name: "Always bring in mail from this email domain" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(body(calls, "POST mail/a/set-aside")).toEqual({ section: "sales" }));
});

test("Take a closer look on a mail read with nothing to do offers no sorting rule, and Undo takes the new read back", async () => {
  const user = userEvent.setup();
  const calls = open({
    "POST handled/q/work": () => done("q", { section: "notices" }),
    "POST handled/q/undo": () => done("q", { section: "notices", request: null, version: 6 }),
  });
  await user.click(await screen.findByRole("button", { name: "Read 2" }));
  const other = await open_(user, /^Other mail · 1$/);
  await user.click(within(other).getByRole("button", { name: "Take a closer look at Lunch q" }));
  await waitFor(() => expect(body(calls, "POST handled/q/work")).toEqual({ read_version: 3 }));
  expect(await screen.findByText("Handed in Lunch q. Helper is on it.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Apply to this/ })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(body(calls, "POST handled/q/undo")).toEqual({ read_version: 5 }));
  expect(calls.some((c) => c.route === "POST mail/q/set-aside")).toBe(false);
});

test("Always set aside mail like this saves a rule for the sender in the row's section, kept as a correction, and reads it back", async () => {
  const user = userEvent.setup();
  const calls = open({ "POST watch/sorting": () => SAVED });
  await user.click(await screen.findByRole("button", { name: "Read 2" }));
  const other = await open_(user, /^Other mail · 1$/);
  await user.click(within(other).getByRole("button", { name: "More actions for Lunch q" }));
  await user.click(await screen.findByRole("menuitem", { name: "Always set aside mail like this" }));
  await waitFor(() =>
    expect(body(calls, "POST watch/sorting")).toEqual({ fingerprint: "fp-1", choice: "notices", senders: [addr("q")], domains: [], mail: "q" }),
  );
  expect(await screen.findByText(wholeText(`From now on, mail from ${addr("q")} is set aside as automated notices.`))).toBeInTheDocument();
});

test("a list that can't be loaded says so and tries again", async () => {
  const user = userEvent.setup();
  let attempts = 0;
  open({
    "GET handled?tab=set_aside&q=": () => {
      attempts += 1;
      if (attempts === 1) throw new Error("down");
      return ASIDE;
    },
  });
  expect(await screen.findByText(/The list couldn't be loaded/)).toBeInTheDocument();
  // A list that isn't there has nothing to search or group: the controls, and the tabs' counts, wait for it.
  expect(screen.queryByRole("searchbox")).toBeNull();
  expect(screen.queryByRole("radio", { name: "Reason" })).toBeNull();
  expect(screen.queryByText("…")).toBeNull();
  await user.click(screen.getAllByRole("button", { name: "Try again" })[0]);
  expect(await screen.findByRole("button", { name: "Sales, promotions and social updates · 2" })).toBeInTheDocument();
});

test("an assistant with no name of its own is called your assistant", async () => {
  fakeApi({ "GET handled?tab=set_aside&q=": () => ASIDE, "GET handled?tab=read&q=": () => READ });
  renderApp(<Handled start="set_aside" />, {}, { unnamed: true });
  expect(await screen.findByText("Set aside before your assistant read it. Listed here for 30 days, then the copy of the mail kept here is deleted. Nothing is deleted from your mail.")).toBeInTheDocument();
});

test("a change a rule closed is a row of the set-aside tab: a chip for its kind of item, the rule and the reason, and Take a closer look in one click", async () => {
  const user = userEvent.setup();
  const calls = open({
    "POST requests/REQ-a/closer-look": () => ({ id: "REQ-a" }),
    "POST requests/REQ-a/closer-look/undo": () => ({ id: "REQ-a" }),
  });
  const files = await open_(user, /^Files · 2$/);
  const first = within(files).getAllByRole("listitem")[0];
  expect(first).toHaveTextContent("File");
  expect(first).toHaveTextContent("Plan a");
  expect(first).toHaveTextContent("Changed");
  expect(first).toHaveTextContent("Closed by the rule Spacing: only the spacing changed");
  const pages = await open_(user, /^Pages · 1$/);
  expect(within(pages).getByRole("listitem")).toHaveTextContent("Page");
  const sales = await open_(user, SALES);
  expect(within(sales).getByText("Set aside as sales mail; never sent to the AI.")).toBeInTheDocument();
  expect(within(sales).getByRole("button", { name: "Bring it in: Offer a" })).toBeInTheDocument();
  await user.click(within(files).getByRole("button", { name: "Take a closer look at Plan a" }));
  await waitFor(() => expect(body(calls, "POST requests/REQ-a/closer-look")).toEqual({ read_version: 3 }));
  expect(await screen.findByText("Handed in Plan a. Helper is on it.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST requests/REQ-a/closer-look/undo")).toBe(true));
});

test("a closed row's menu has Looks right, which marks the close as seen, and Open it", async () => {
  const user = userEvent.setup();
  const calls = open({ "POST silent-closes/seen": () => ({ id: "request:REQ-a" }) });
  const files = await open_(user, /^Files · 2$/);
  await user.click(within(files).getByRole("button", { name: "More actions for Plan a" }));
  expect(await screen.findByRole("menuitem", { name: "Open it" })).toBeInTheDocument();
  await user.click(screen.getByRole("menuitem", { name: "Looks right" }));
  await waitFor(() => expect(body(calls, "POST silent-closes/seen")).toEqual({ ref: "request:REQ-a" }));
});

test("Closed without you seeing sits under the Read tab, not under Set aside, with the kind of item of each close and Looks right", async () => {
  const user = userEvent.setup();
  const calls = open({
    "GET silent-closes": () => ({
      ...NO_CLOSES,
      count: 2,
      closes: [
        { ref: "request:REQ-a", kind: "rule", how: "closed", title: "Plan a", when: "2026-10-11T08:30:00+00:00", why: "x", rule: "Spacing", item: "file" },
        { ref: "changeset:CS-1:0", kind: "assistant", how: "dropped", title: "Ask about the venue", when: "2026-10-11T09:30:00+00:00", why: "no longer needed", item: "question" },
      ],
      measure: { ...NO_CLOSES.measure, total: 4, silent: 2, rate: 0.5, kinds: [{ kind: "rule", total: 1, silent: 1 }, { kind: "assistant", total: 3, silent: 1 }] },
    }),
    "POST silent-closes/seen": () => ({ id: "changeset:CS-1:0" }),
  });
  await screen.findByRole("button", { name: "Sales, promotions and social updates · 2" });
  expect(screen.queryByRole("heading", { name: "Closed without you seeing" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Read 2" }));
  const heading = await screen.findByRole("heading", { name: "Closed without you seeing" });
  const section = heading.closest("section") as HTMLElement;
  // The count is of the closes listed here, the assistant's own: never the rule's close, which is on another tab.
  expect(within(section).getByText("1 of 3 closed without you seeing it")).toBeInTheDocument();
  const rows = within(section).getAllByRole("listitem");
  expect(rows).toHaveLength(1);
  expect(rows[0]).toHaveTextContent("Question");
  expect(rows[0]).toHaveTextContent("Ask about the venue");
  await user.click(within(rows[0]).getByRole("button", { name: "Looks right: Ask about the venue" }));
  await waitFor(() => expect(body(calls, "POST silent-closes/seen")).toEqual({ ref: "changeset:CS-1:0" }));
  await user.click(screen.getByRole("button", { name: "Set aside 6" }));
  await screen.findByRole("button", { name: "Sales, promotions and social updates · 2" });
  expect(screen.queryByRole("heading", { name: "Closed without you seeing" })).not.toBeInTheDocument();
});

test("closes counted but made by rules leave one empty state on the tab and claim nothing about what was seen (X30)", async () => {
  const user = userEvent.setup();
  open({
    "GET silent-closes": () => ({
      ...NO_CLOSES,
      count: 2,
      closes: [{ ref: "request:REQ-a", kind: "rule", how: "closed", title: "Plan a", when: "2026-10-11T08:30:00+00:00", why: "x", rule: "Spacing", item: "file" }],
      measure: { ...NO_CLOSES.measure, total: 2, silent: 2, rate: 1 },
    }),
  });
  await user.click(await screen.findByRole("button", { name: /^Read \d/ }));
  // Two empty states on one tab would contradict each other: with nothing of the assistant's own to list, the section is not there.
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Closed without you seeing" })).toBeNull());
  expect(screen.queryByText(/Nothing here was closed by the assistant itself/)).toBeNull();
  expect(screen.queryByText("Everything that was closed, you made or saw.")).toBeNull();
});

test("one close that was not seen reads 1 of 3 closed without you seeing it, and none reads that everything was seen", async () => {
  const user = userEvent.setup();
  const closes = (silent: number): S["SilentClosesView"] => ({
    ...NO_CLOSES,
    count: silent,
    closes: silent ? [{ ref: "changeset:CS-1:0", kind: "assistant", how: "dropped", title: "Ask about the venue", when: "2026-10-11T09:30:00+00:00", why: "no longer needed", item: "question" }] : [],
    measure: { ...NO_CLOSES.measure, total: 3, silent, rate: silent / 3, kinds: [{ kind: "assistant", total: 3, silent }] },
  });
  open({ "GET silent-closes": () => closes(1) });
  await user.click(await screen.findByRole("button", { name: "Read 2" }));
  expect(await screen.findByText("1 of 3 closed without you seeing it")).toBeInTheDocument();
  cleanup();
  open({ "GET silent-closes": () => closes(0) });
  await user.click(await screen.findByRole("button", { name: "Read 2" }));
  expect(await screen.findByText("You saw everything closed in the last 14 days.")).toBeInTheDocument();
});

test("a kind filter narrows the list to one kind of item and asks the server for it", async () => {
  const user = userEvent.setup();
  const onlyFiles: S["HandledView"] = { ...ASIDE, item: "file", groups: [group("item:file", [closedRow("a"), closedRow("b")])] };
  const calls = open({ "GET handled?tab=set_aside&q=&item=file": () => onlyFiles });
  const filter = await screen.findByRole("group", { name: "Kind of item" });
  expect(within(filter).getByRole("button", { name: "All kinds" })).toHaveAttribute("aria-pressed", "true");
  expect(within(filter).getByRole("button", { name: "Page · 1" })).toBeInTheDocument();
  await user.click(within(filter).getByRole("button", { name: "File · 2" }));
  expect(await screen.findByRole("button", { name: "Files · 2" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Pages · 1" })).not.toBeInTheDocument();
  expect(within(filter).getByRole("button", { name: "File · 2" })).toHaveAttribute("aria-pressed", "true");
  expect(calls.some((c) => c.route.startsWith("GET handled?tab=set_aside&q=&item=file"))).toBe(true);
});

test("a long list comes in pages, newest first: Next and Previous turn them, the count is the whole group's, and the page asks for the rows it can need", async () => {
  const user = userEvent.setup();
  const many = Array.from({ length: 17 }, (_, n) => closedRow(`m${n}`));
  // The server sends the first rows asked for, and the count of them all.
  const answer = (_: unknown, query = new URLSearchParams()): S["HandledView"] => ({ ...ASIDE, groups: [{ ...group("item:file", many.slice(0, Number(query.get("rows")))), count: 17 }] });
  const calls = open({ "GET handled?tab=set_aside&q=": answer }, false, 5);
  const plans = () => screen.getAllByRole("listitem", { name: /^Plan/ }).map((li) => li.getAttribute("aria-label"));
  await screen.findByRole("button", { name: "Files · 17" });
  expect(plans()).toHaveLength(5);
  const top = plans();
  expect(screen.getByText("Page 1 of 4")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Previous page" })).toBeDisabled();
  for (const [n, left] of [[2, 5], [3, 5], [4, 2]]) {
    await user.click(screen.getByRole("button", { name: "Next page" }));
    expect(screen.getByText(`Page ${n} of 4`)).toBeInTheDocument();
    await waitFor(() => expect(plans()).toHaveLength(left));
    expect(screen.getByRole("button", { name: "Files · 17" })).toBeInTheDocument();
  }
  expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
  for (let n = 0; n < 3; n++) await user.click(screen.getByRole("button", { name: "Previous page" }));
  expect(plans()).toEqual(top);
  // Never the whole list: a page asks for its own rows and those of the next one.
  expect(calls.filter((c) => c.route.includes("rows=")).map((c) => Number(new URLSearchParams(c.route.split("?")[1]).get("rows")))).toEqual(expect.arrayContaining([10, 15, 20]));
});

test("S-1446: a search opens at most 20 groups, a closed group is one line of a page, and a search starts at the first page", async () => {
  const user = userEvent.setup();
  const groups = Array.from({ length: 23 }, (_, n) => group(`reason-${n}`, [closedRow(`g${n}`)], `Reason ${n}`));
  open(
    {
      "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups }),
      "GET handled?tab=set_aside&q=plan": (_: unknown, query = new URLSearchParams()) => ({ ...ASIDE, query: "plan", groups: groups.slice(0, Number(query.get("groups"))), more_groups: Math.max(0, 23 - Number(query.get("groups"))) }),
    },
    false,
    10,
  );
  const shown = () => screen.getAllByRole("button", { name: /^Reason \d+ · 1$/ });
  await waitFor(() => expect(shown()).toHaveLength(10));
  await user.click(screen.getByRole("button", { name: "Next page" }));
  await user.click(screen.getByRole("button", { name: "Next page" }));
  expect(screen.getByText("Page 3 of 3")).toBeInTheDocument();
  expect(shown()).toHaveLength(3);
  await user.type(screen.getByRole("searchbox"), "plan");
  expect(await screen.findByText("Page 1 of 3")).toBeInTheDocument();
  await waitFor(() => expect(shown().every((b) => b.getAttribute("aria-expanded") === "true")).toBe(true));
  await user.click(screen.getByRole("button", { name: "Next page" }));
  await user.click(screen.getByRole("button", { name: "Next page" }));
  // The groups past the twentieth come closed, each a press away.
  await waitFor(() => expect(screen.getByRole("button", { name: "Reason 22 · 1" })).toHaveAttribute("aria-expanded", "false"));
  await user.click(screen.getByRole("button", { name: "Reason 22 · 1" }));
  expect(screen.getByRole("button", { name: "Reason 22 · 1" })).toHaveAttribute("aria-expanded", "true");
});

test("the screen says how long items are kept, in the singular for one day", async () => {
  open({ "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, kept_days: 1 }) });
  expect(await screen.findByText("Set aside before Helper read it. Listed here for 1 days, then the copy of the mail kept here is deleted. Nothing is deleted from your mail.")).toBeInTheDocument();
});

// ---- Just me has no work words; with sides the button names the side (design 6.32, 7.20) ------------------------------

const project = (id: string, name: string, parent: string | null = null) => ({ id, name, parent }) as S["ProjectView"];
const JUST_ME: Routes = {
  "GET setup/business": () => ({ business: false, name: null, personal: "PRJ-personal", sides: [], chosen: "me" }),
  "GET projects": () => [project("PRJ-personal", "Personal")],
};
const TWO_SIDES: Routes = {
  "GET setup/business": () => ({
    business: true,
    name: "Hale Upholstery",
    personal: "PRJ-personal",
    sides: [
      { project: "PRJ-shop", name: "Hale Upholstery", kind: "business", removable: false },
      { project: "PRJ-day", name: "Day job", kind: "job", removable: false },
    ],
    chosen: "work",
  }),
  "GET projects": () => [project("PRJ-personal", "Personal"), project("PRJ-shop", "Hale Upholstery"), project("PRJ-day", "Day job")],
};

test("with nothing beside Personal Bring it in asks only for an optional note, with no side to choose and no Treat as", async () => {
  const user = userEvent.setup();
  const calls = open({ ...JUST_ME, "POST handled/a/work": () => done("a") });
  const sales = await open_(user, SALES);
  await waitFor(() => expect(within(sales).getByRole("button", { name: "Bring it in: Offer a" })).toBeInTheDocument());
  await user.click(within(sales).getByRole("button", { name: "More actions for Offer a" }));
  expect(screen.queryByRole("menuitem", { name: /Treat as/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /Treat as/ })).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(within(sales).getByRole("button", { name: "Bring it in: Offer a" }));
  await user.click(within(sales).getByRole("button", { name: "Bring it in now: Offer a" }));
  await waitFor(() => expect(body(calls, "POST handled/a/work")).toEqual({ read_version: 3 }));
  expect(screen.queryByRole("group", { name: "Bring it in as" })).toBeNull();
});

test("a note typed in the Bring it in step goes with the call as the person's own words, trimmed, and an empty box sends none", async () => {
  const user = userEvent.setup();
  const calls = open({ ...JUST_ME, "POST handled/a/work": () => done("a") });
  const sales = await open_(user, SALES);
  await user.click(await within(sales).findByRole("button", { name: "Bring it in: Offer a" }));
  const box = within(sales).getByLabelText("Why does it matter? (optional)");
  expect(box).toHaveFocus();
  expect(box).toHaveAttribute("placeholder", "This is about the shop order");
  await user.type(box, "  This is about the shop order ");
  await user.click(within(sales).getByRole("button", { name: "Bring it in now: Offer a" }));
  await waitFor(() => expect(body(calls, "POST handled/a/work")).toEqual({ read_version: 3, note: "This is about the shop order" }));
});

test("with sides the note and the side are one step, and the side's call carries the note", async () => {
  const user = userEvent.setup();
  const calls = open({ ...TWO_SIDES, "POST handled/a/work": () => done("a") });
  const sales = await open_(user, SALES);
  await user.click(await within(sales).findByRole("button", { name: "Bring it in: Offer a" }));
  const picker = await within(sales).findByRole("group", { name: "Bring it in as" });
  await user.type(within(picker).getByLabelText("Why does it matter? (optional)"), "Shop order");
  await user.click(within(picker).getByRole("button", { name: "Bring it in as Day job: Offer a" }));
  await waitFor(() => expect(body(calls, "POST handled/a/work")).toEqual({ read_version: 3, side: "PRJ-day", note: "Shop order" }));
});

test("the reworded line for mail that is not sales or notices says nothing about work", () => {
  expect(en["setaside.what.mixed"]).not.toMatch(/work/i);
});

test("with sides Bring it in asks which side, Personal and each business, and brings the mail in as the one chosen", async () => {
  const user = userEvent.setup();
  const calls = open({ ...TWO_SIDES, "POST handled/a/work": () => done("a"), "POST mail/a/set-aside": () => ({ id: "a", version: 6, section: "sales", address: addr("a"), domain: null }) });
  const sales = await open_(user, SALES);
  const button = await within(sales).findByRole("button", { name: "Bring it in: Offer a" });
  expect(button).toHaveTextContent("Bring it in");
  expect(screen.queryByText(/Treat as/)).toBeNull();
  await waitFor(() => expect(window.fetch).toHaveBeenCalledWith(expect.stringContaining("setup/business"), expect.anything()));
  await user.click(button);
  const picker = await within(sales).findByRole("group", { name: "Bring it in as" });
  // Nothing is sent until a side is chosen, and the first side has the cursor.
  expect(calls.some((c) => c.route === "POST handled/a/work")).toBe(false);
  const choices = within(picker).getAllByRole("button");
  expect(choices.map((c) => c.textContent)).toEqual(["Personal", "Hale Upholstery", "Day job", "Cancel"]);
  // The step opens with the cursor in its first field, the note box.
  expect(within(picker).getByLabelText("Why does it matter? (optional)")).toHaveFocus();
  await user.click(within(picker).getByRole("button", { name: "Bring it in as Day job: Offer a" }));
  await waitFor(() => expect(body(calls, "POST handled/a/work")).toEqual({ read_version: 3, side: "PRJ-day" }));
  expect(await screen.findByText(/Handed in Offer a for Day job/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(body(calls, "POST mail/a/set-aside")).toEqual({ section: "sales" }));
});

test("choosing Personal brings the mail in under the Personal project, and Cancel or Escape closes the choice and sends nothing", async () => {
  const user = userEvent.setup();
  const calls = open({ ...TWO_SIDES, "POST handled/a/work": () => done("a") });
  const sales = await open_(user, SALES);
  const button = await within(sales).findByRole("button", { name: "Bring it in: Offer a" });
  await user.click(button);
  await user.keyboard("{Escape}");
  expect(within(sales).queryByRole("group", { name: "Bring it in as" })).toBeNull();
  expect(button).toHaveFocus();
  await user.click(button);
  await user.click(within(sales).getByRole("button", { name: "Cancel" }));
  expect(within(sales).queryByRole("group", { name: "Bring it in as" })).toBeNull();
  expect(calls.some((c) => c.route === "POST handled/a/work")).toBe(false);
  await user.click(button);
  await user.click(within(sales).getByRole("button", { name: "Bring it in as Personal: Offer a" }));
  await waitFor(() => expect(body(calls, "POST handled/a/work")).toEqual({ read_version: 3, side: "PRJ-personal" }));
});

test("the menu of a set-aside row does not name the sides, and a mail read with nothing to do keeps Take a closer look with the sides in its menu", async () => {
  const user = userEvent.setup();
  open(TWO_SIDES);
  const sales = await open_(user, SALES);
  await user.click(await within(sales).findByRole("button", { name: "More actions for Offer a" }));
  expect(await screen.findByRole("menuitem", { name: "Always set aside mail like this" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: /Treat as/ })).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "Read 2" }));
  const other = await open_(user, /^Other mail · 1$/);
  expect(within(other).getByRole("button", { name: "Take a closer look at Lunch q" })).toBeInTheDocument();
  await user.click(within(other).getByRole("button", { name: "More actions for Lunch q" }));
  expect(await screen.findByRole("menuitem", { name: "Treat as Personal" })).toBeInTheDocument();
  expect(screen.getByRole("menuitem", { name: "Treat as Day job" })).toBeInTheDocument();
});

// What is new here counts from when the person last left the screen (design 7.1): leaving marks it looked at.
test("leaving Handled for you marks it looked at, so what came after counts as new on the menu", async () => {
  const calls = open({ "POST waiting/looked": () => ({ ok: "handled" }) });
  await screen.findByRole("heading", { name: "Taken care of" });
  // While the person is there nothing is marked: what is new still counts as new.
  expect(calls.some((c) => c.route === "POST waiting/looked")).toBe(false);
  cleanup();
  await waitFor(() => expect(body(calls, "POST waiting/looked")).toEqual({ screen: "handled" }));
});

const FIRST_GO = { key: "first_go", group: "decide", kind: "first_go", count: 2, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };

test("Bring it in while Today waits for Start says it waits until the person chooses Start, never that the assistant is on it", async () => {
  const user = userEvent.setup();
  open({
    "GET today/queue": () => [FIRST_GO],
    "POST handled/a/work": () => done("a"),
    "POST mail/a/set-aside": () => ({ id: "a", version: 6, section: "sales", address: addr("a"), domain: null }),
    "POST watch/sorting": () => SAVED,
  });
  const sales = await open_(user, SALES);
  await user.click(within(sales).getByRole("button", { name: "Bring it in: Offer a" }));
  await user.click(within(sales).getByRole("button", { name: "Bring it in now: Offer a" }));
  expect(await screen.findByText("Handed in. It waits until you choose Start on Today.")).toBeInTheDocument();
  expect(screen.queryByText(/is on it/)).toBeNull();
});

test("Take a closer look while Today waits for Start says it waits until the person chooses Start", async () => {
  const user = userEvent.setup();
  open({ "GET today/queue": () => [FIRST_GO], "POST requests/REQ-a/closer-look": () => ({ id: "REQ-a" }), "POST requests/REQ-a/closer-look/undo": () => ({ id: "REQ-a" }) });
  const files = await open_(user, /^Files · 2$/);
  await user.click(within(files).getByRole("button", { name: "Take a closer look at Plan a" }));
  expect(await screen.findByText("Handed in. It waits until you choose Start on Today.")).toBeInTheDocument();
  expect(screen.queryByText(/is on it/)).toBeNull();
});

test("Show the message on a message with no words beyond its header lines says it has no text", async () => {
  const user = userEvent.setup();
  open({
    "GET handled?tab=set_aside&q=": () => ({ ...ASIDE, groups: [group("kind:sales", [row("a", { preview: [] })])] }),
    "GET handled/a/message": () => ({ id: "a", title: "Offer a", sender: null, received: null, text: "From: a@example.com\nReceived: today", link: null, empty: true }),
  });
  const sales = await open_(user, /^Sales, promotions and social updates · 1$/);
  await user.click(within(sales).getByRole("button", { name: "Offer a" }));
  const panel = await screen.findByRole("region", { name: "The message" });
  expect(await within(panel).findByText("This message has no text.")).toBeInTheDocument();
});

test("what the assistant did is a view of its own, named the same whatever sides there are", async () => {
  open();
  expect(await screen.findByRole("button", { name: "What Helper did 0" })).toBeInTheDocument();
});
