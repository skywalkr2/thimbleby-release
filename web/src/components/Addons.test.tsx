import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { day } from "../lib/dates";
import { wordsOfWork } from "../lib/packs";
import { RestartNotice, RestartProvider } from "../lib/restart";
import { Refuse, fakeApi, renderApp } from "../test-utils";
import { Addons } from "./Addons";

type Pack = S["PackView"];
type Summary = S["PackSummary"];
type Packs = S["PacksView"];

const NOTHING: Summary = {
  adds: { item_types: [], screens: 0, today: 0, ai_work: 0, actions: 0, setup_steps: 0, sources: 0 },
  reaches: { sign_ins: [], hosts: [], programs: [], keys: 0 },
  keeps: "open",
};

function summary(extra: { adds?: Partial<Summary["adds"]>; reaches?: Partial<Summary["reaches"]>; keeps?: Summary["keeps"] } = {}): Summary {
  return {
    adds: { ...NOTHING.adds, ...extra.adds },
    reaches: { ...NOTHING.reaches, ...extra.reaches },
    keeps: extra.keeps ?? "open",
  };
}

/** Install is asked for twice: the row's button opens what the add-on will ask for, and the sheet's Install goes on. */
async function install(user: ReturnType<typeof userEvent.setup>, scope: HTMLElement, name: string) {
  await user.click(within(scope).getByRole("button", { name }));
  const sheet = await screen.findByRole("dialog", { name: /^Before you add/ });
  await user.click(within(sheet).getByRole("button", { name: "Add" }));
}

const HOST = "packs.example.com";
const SITE = "print.example.com";
const LINK = "https://" + SITE + "/x";

function pack(id: string, extra: Partial<Pack> = {}): Pack {
  return {
    id,
    name: `Name of ${id}`,
    summary: `What ${id} does`,
    publisher: `Publisher of ${id}`,
    maintainers: false,
    updated: "2026-09-01",
    version: "1.0.0",
    price: { model: "free", amount: null, currency: "USD", period: null, note: "" },
    homepage: null,
    homepage_domain: null,
    install: `install ${id}`,
    compatible: null,
    installed_version: null,
    removable: false,
    enabled: false,
    feed: HOST,
    what: summary(),
    costs: [],
    ...extra,
  };
}

function feed(extra: Partial<S["PackFeedView"]> = {}): S["PackFeedView"] {
  return { domain: HOST, error: null, notes: [], read_at: "2026-10-01T09:30:00+00:00", own: false, signed: true, unsigned: false, ...extra };
}

function view(extra: Partial<Packs> = {}): Packs {
  return { enabled: true, feeds: [feed()], available: [], installed: [], ...extra };
}

function open(data: Packs, more: Record<string, (body: unknown) => unknown> = {}) {
  const calls = fakeApi({ "GET packs": () => data, ...more });
  const onBack = vi.fn();
  renderApp(<Addons onBack={onBack} />);
  return { calls, onBack, user: userEvent.setup() };
}

const row = async (name: string) => (await screen.findByRole("listitem", { name })).closest("li")!;

test("every add-on is in one list, with no tabs: an installed one says Installed and offers Open, one to get offers Add (S-1349)", async () => {
  open(
    view({
      available: [pack("fresh", { installable: true })],
      installed: [{ ...installedRows(true)[0], name: "mine", state: "enabled" }],
    }),
  );
  expect(await screen.findByText("Name of fresh")).toBeInTheDocument();
  expect(screen.queryByRole("tab")).toBeNull();
  expect(screen.queryByRole("tablist")).toBeNull();
  const mine = await row("Mine");
  expect(within(mine).getByText("Installed · On")).toBeInTheDocument();
  expect(within(mine).getByRole("button", { name: "Open Mine" })).toBeInTheDocument();
  expect(within(mine).queryByRole("button", { name: /^Add / })).toBeNull();
  const fresh = await row("Name of fresh");
  expect(within(fresh).getByRole("button", { name: "Add Name of fresh" })).toBeInTheDocument();
  expect(within(fresh).queryByRole("button", { name: /^Open / })).toBeNull();
  // Installed ones come first.
  const names = screen.getAllByRole("listitem", { name: /^(Mine|Name of fresh)$/ }).map((li) => li.textContent ?? "");
  expect(names[0]).toMatch(/Mine/);
});

test("Open on an installed add-on with no page of its own opens its details in the row (S-1349)", async () => {
  const user = userEvent.setup();
  open(view({ installed: [{ ...installedRows(true)[0], name: "mine", state: "enabled" }] }));
  const mine = await row("Mine");
  const details = mine.querySelector("details[data-pack-details]") as HTMLDetailsElement;
  expect(details.open).toBe(false);
  await user.click(within(mine).getByRole("button", { name: "Open Mine" }));
  expect(details.open).toBe(true);
});

test("Back to Settings goes back", async () => {
  const { user, onBack } = open(view());
  await user.click(screen.getByRole("button", { name: "Back to Settings" }));
  expect(onBack).toHaveBeenCalled();
});

test("each price model is written in words, with the publisher's note after it", async () => {
  const price = (model: S["PackPrice"]["model"], extra: Partial<S["PackPrice"]> = {}) => ({
    model,
    amount: null,
    currency: "USD",
    period: null,
    note: "",
    ...extra,
  });
  open(
    view({
      available: [
        pack("free", { price: price("free") }),
        pack("once", { price: price("one_time", { amount: 12 }) }),
        pack("month", { price: price("subscription", { amount: 4.5, period: "month" }) }),
        pack("year", { price: price("subscription", { amount: 40, period: "year" }) }),
        pack("see", { price: price("see_publisher") }),
        pack("noted", { price: price("free", { note: "Support is extra" }) }),
        pack("euro", { price: price("one_time", { amount: 9, currency: "EUR" }) }),
      ],
    }),
  );
  expect(await within(await row("Name of free")).findByText("Free")).toBeInTheDocument();
  expect(within(await row("Name of once")).getByText("$12.00 one time")).toBeInTheDocument();
  expect(within(await row("Name of month")).getByText("$4.50 a month")).toBeInTheDocument();
  expect(within(await row("Name of year")).getByText("$40.00 a year")).toBeInTheDocument();
  expect(within(await row("Name of see")).getByText("Price on the publisher's page")).toBeInTheDocument();
  expect(within(await row("Name of noted")).getByText("Free · Support is extra")).toBeInTheDocument();
  expect(within(await row("Name of euro")).getByText("9.00 EUR one time")).toBeInTheDocument();
});

test("the header says who made it, the publisher, when it was updated and whether it works with this version", async () => {
  open(
    view({
      available: [
        pack("mine", { maintainers: true, compatible: true }),
        pack("theirs", { compatible: false }),
        pack("unknown", { compatible: null }),
      ],
    }),
  );
  const mine = await row("Name of mine");
  expect(mine).toHaveTextContent(`Made by the app's developers · Publisher of mine · updated ${day("2026-09-01")} · Works with this version`);
  expect(await row("Name of theirs")).toHaveTextContent(`Made by someone else · Publisher of theirs · updated ${day("2026-09-01")} · Needs a different version of the app`);
  const unknown = await row("Name of unknown");
  expect(unknown).toHaveTextContent(`Made by someone else · Publisher of unknown · updated ${day("2026-09-01")}`);
  expect(unknown).not.toHaveTextContent("Works with");
  expect(unknown).not.toHaveTextContent("Needs a different");
  expect(within(mine).getByText("What mine does")).toBeInTheDocument();
});

test("Adds, Reaches and Keeps are short lists in plain words, and zeros are left out", async () => {
  open(
    view({
      available: [
        pack("full", {
          what: summary({
            adds: { item_types: ["book", "chapter"], screens: 1, today: 1, ai_work: 2, actions: 3, setup_steps: 1, sources: 2 },
            reaches: { sign_ins: ["your print service account"], hosts: [SITE, "files.example.com"], programs: ["ebook-checker"], keys: 1 },
            keeps: "restricted",
          }),
        }),
        pack("plain", { what: summary({ adds: { screens: 2 }, keeps: "internal" }) }),
        pack("open", { what: summary({ keeps: "open" }) }),
      ],
    }),
  );
  const full = await row("Name of full");
  const adds = within(full).getByRole("list", { name: "Adds" });
  expect(within(adds).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    "Kinds of items: book, chapter",
    "1 screen",
    "1 kind of item on Today",
    "2 kinds of AI work",
    "3 actions",
    "1 setup step",
    "2 places it keeps reading",
  ]);
  const reaches = within(full).getByRole("list", { name: "What it can access" });
  expect(within(reaches).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    "Signs in to: your print service account",
    `Websites: ${SITE}, files.example.com`,
    "Programs on this computer: ebook-checker",
    "Access keys you provide: 1",
  ]);
  expect(full).toHaveTextContent("May store private material; only approved AI accounts can read it.");

  const plain = await row("Name of plain");
  expect(within(within(plain).getByRole("list", { name: "Adds" })).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["2 screens"]);
  expect(within(plain).getByText("Nothing outside the app")).toBeInTheDocument();
  expect(plain).toHaveTextContent("Holds confidential material.");
  expect(plain).not.toHaveTextContent("Programs on this computer");
  expect(plain).not.toHaveTextContent("Keys you provide");

  const open_ = await row("Name of open");
  expect(open_).toHaveTextContent("Holds nothing private.");
  expect(within(open_).getByText("Nothing you would see on screen")).toBeInTheDocument();
});

test("AI cost shows a price, the size of the work, or that no account is set up", async () => {
  open(
    view({
      available: [
        pack("costly", {
          costs: [
            { label: "Drafting a chapter", tokens: 8000, usd: 0.04, account: true },
            { label: "Checking a line", tokens: 500, usd: 0.004, account: true },
            { label: "Reading a source", tokens: 13333, usd: null, account: true },
            { label: "Reviewing a book", tokens: 5000, usd: null, account: false },
          ],
        }),
        pack("free"),
      ],
    }),
  );
  const costly = await row("Name of costly");
  const list = within(costly).getByRole("list", { name: "AI work on your accounts" });
  expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    "Drafting a chapter: about $0.04",
    "Checking a line: about $0.004",
    "Reading a source: about 10,000 words to process",
    "Reviewing a book: no AI account set up for this yet",
  ]);
  expect(costly).not.toHaveTextContent(/tokens/i);
  expect(costly).toHaveTextContent("These are estimates");
  expect(within(await row("Name of free")).queryByText("AI work on your accounts")).toBeNull();
});

test("words of AI work are tokens at 0.75 words each, to two significant figures", () => {
  expect(wordsOfWork(13333)).toBe(10000);
  expect(wordsOfWork(2000)).toBe(1500);
  expect(wordsOfWork(1234567)).toBe(930000);
  expect(wordsOfWork(40)).toBe(30);
  expect(wordsOfWork(0)).toBe(1);
});

test("How to get it shows the install text to copy, offers nothing to try, and Copy puts it on the clipboard", async () => {
  const { user } = open(view({ available: [pack("tool", { install: "get-pack tool --yes" })] }));
  const tool = await row("Name of tool");
  await user.click(within(tool).getByRole("button", { name: "How to get Name of tool" }));
  const dialog = await screen.findByRole("dialog", { name: "How to get Name of tool" });
  expect(within(dialog).getByText("get-pack tool --yes")).toBeInTheDocument();
  expect(within(dialog).getByText(/Read these publisher instructions before running anything/)).toBeInTheDocument();
  expect(within(dialog).queryByText(/sample data|made-up data/i)).toBeNull();
  expect(within(dialog).queryByText(/demo/i)).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Copy the install steps" }));
  expect(await navigator.clipboard.readText()).toBe("get-pack tool --yes");
  await user.click(within(dialog).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("copying that is blocked says so", async () => {
  const { user } = open(view({ available: [pack("tool")] }));
  await user.click(within(await row("Name of tool")).getByRole("button", { name: "How to get Name of tool" }));
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValueOnce(new Error("blocked"));
  await user.click(await screen.findByRole("button", { name: "Copy the install steps" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/Copying wasn't allowed/);
});

test("the publisher's page is in the row's menu, opens in a new tab, and always shows its real domain", async () => {
  const { user } = open(view({ available: [pack("site", { homepage: `https://${SITE}/tool`, homepage_domain: SITE })] }));
  const site = await row("Name of site");
  expect(site).toHaveTextContent(`Publisher's page: ${SITE}`);
  await user.click(within(site).getByRole("button", { name: "More actions for Name of site" }));
  const link = await screen.findByRole("menuitem", { name: `Publisher's page (${SITE})` });
  expect(link).toHaveAttribute("href", `https://${SITE}/tool`);
  expect(link).toHaveAttribute("target", "_blank");
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
});

test("a pack with no page, or one that isn't a web address, offers no link", async () => {
  open(
    view({
      available: [pack("none"), pack("bad", { homepage: "javascript:alert(1)", homepage_domain: "alert" })],
    }),
  );
  expect(screen.queryByRole("button", { name: "More actions for Name of none" })).toBeNull();
  await row("Name of bad");
  expect(screen.queryByRole("button", { name: "More actions for Name of bad" })).toBeNull();
  expect(document.querySelector("a[href^='javascript']")).toBeNull();
});

test("an installed pack that is off says how to turn it on, and a newer version shows on its row with the way to get it as the main button", async () => {
  const { user } = open(
    view({
      available: [
        pack("off", { installed_version: "1.0.0", enabled: false }),
        pack("old", { installed_version: "0.9.0", enabled: true, version: "1.0.0", update_ready: true, install: "upgrade old" }),
        pack("current", { installed_version: "1.0.0", enabled: true }),
      ],
    }),
  );
  const off = await row("Name of off");
  expect(off).toHaveTextContent("Installed (version 1.0.0) and off");
  expect(within(off).getByRole("button", { name: "Turn on Name of off" })).toBeInTheDocument();
  expect(off).not.toHaveTextContent("Turn on in Settings");
  expect(within(off).queryByRole("button", { name: /How to get/ })).toBeNull();

  const old = await row("Name of old");
  expect(old).toHaveTextContent("Update available: 0.9.0 → 1.0.0");
  expect(within(old).queryByRole("button", { name: "How to get Name of old" })).toBeNull();
  await user.click(within(old).getByRole("button", { name: "How to get the update of Name of old" }));
  expect(await screen.findByText("upgrade old")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

  const current = await row("Name of current");
  expect(current).toHaveTextContent("Installed (version 1.0.0) and on");
  expect(current).not.toHaveTextContent("Update available");
  expect(within(current).queryByRole("button", { name: /^Turn / })).toBeNull();
  expect(within(current).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Open Name of current"]);
});

test("when the catalog is off, nothing is listed and the reason is given", async () => {
  open(view({ enabled: false, feeds: [] }));
  expect(await screen.findByText("The list of add-ons is turned off in Settings.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Refresh" })).toBeNull();
});

test("with no list of add-ons it says there are none to install yet, in plain words, beside the form that adds a list (S-1684)", async () => {
  open(view({ feeds: [] }));
  const note = await screen.findByText("There are no add-ons to install yet. If you were given the address of a list of add-ons, you can add that list.");
  expect(note).not.toHaveTextContent(/catalog|this copy of the app/);
  expect(screen.getByRole("heading", { name: "Add a list of add-ons" })).toBeInTheDocument();
});

test("a catalog with no packs says none are listed yet", async () => {
  open(view());
  expect(await screen.findByText("No add-ons are listed yet.")).toBeInTheDocument();
  expect(screen.getByText(`${HOST} · read`, { exact: false })).toBeInTheDocument();
});

test("the app's own catalog is shown as its add-on list with when it was read, never its address; catalogs the person added keep their domain", async () => {
  open(view({ feeds: [feed({ own: true, domain: "shipped.example.net" }), feed({ domain: "more.example.com", removable: true, address: "https://" + "more.example.com/packs.yaml" })] }));
  expect(await screen.findByText(/^Thimbleby's add-on list · read /)).toBeInTheDocument();
  // The address of the app's own catalog is not on the screen at all, in text or in a label.
  expect(document.body.textContent ?? "").not.toContain("shipped.example.net");
  expect(screen.queryByRole("button", { name: /shipped\.example\.net/ })).toBeNull();
  expect(screen.getByText(/^more\.example\.com · read /)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Remove the list at more.example.com" })).toBeInTheDocument();
});

test("the app's own catalog that was never read says so by its name, and a wording sheet entry can name the app another way", async () => {
  fakeApi({ "GET packs": () => view({ feeds: [feed({ own: true, read_at: null, domain: "shipped.example.net" })] }) });
  renderApp(<Addons />, { "app.name": "Thimbleby" });
  expect(await screen.findByText("Thimbleby's add-on list · not read yet")).toBeInTheDocument();
  expect(document.body.textContent ?? "").not.toContain("shipped.example.net");
});

test("'Signs in to' names each sign-in by the label its add-on gives it, never an id, and says only that it signs in where no label is known", async () => {
  open(
    view({
      available: [
        pack("known", { what: summary({ reaches: { sign_ins: ["your Example account"] } }) }),
        pack("unknown", { what: summary({ reaches: { sign_ins: [""] } }) }),
      ],
    }),
  );
  const known = within(await row("Name of known")).getByRole("list", { name: "What it can access" });
  expect(known).toHaveTextContent("Signs in to: your Example account");
  const unknown = within(await row("Name of unknown")).getByRole("list", { name: "What it can access" });
  expect(unknown).toHaveTextContent("Signs in to a service as you");
  expect(unknown).not.toHaveTextContent("Signs in to:");
  expect(document.body.textContent ?? "").not.toMatch(/Signs in to: (account|sign.?in)/i);
});

test("a catalog that couldn't be read is not described as having no packs, and says why", async () => {
  open(view({ feeds: [feed({ error: "Offline: there is no internet connection", read_at: null })] }));
  // One failed card with its one Try again, and the reason said once, in the Catalog.
  expect(await screen.findByText("No add-ons are listed: the list of add-ons couldn't be reached. Offline: there is no internet connection")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  expect(screen.queryByText("No add-ons are listed yet.")).toBeNull();
  expect(screen.getAllByText(/Offline: there is no internet connection/)).toHaveLength(1);
  expect(document.body.textContent ?? "").not.toMatch(/couldn't read it/);
});

test("a catalog served from this computer is named for that, never by its number", async () => {
  open(view({ feeds: [feed({ domain: "127.0.0.1", address: "http://127.0.0.1:8000/packs.yaml", removable: true })] }));
  expect(await screen.findByText(/^A list on this computer · read /)).toBeInTheDocument();
  expect(document.body.textContent ?? "").not.toMatch(/127\.0\.0\.1|\.yaml/);
});

test("with one catalog read and another failing, the list is still just empty", async () => {
  open(view({ feeds: [feed(), feed({ domain: "other.example.com", error: "it isn't a catalog file" })] }));
  expect(await screen.findByText("No add-ons are listed yet.")).toBeInTheDocument();
});

test("each catalog shows its domain and when it was read, an error in words, and its notes behind a disclosure", async () => {
  const { user } = open(
    view({
      available: [pack("a")],
      feeds: [
        feed({ read_at: null, error: "It could not be reached", notes: ["Skipped one entry", "Skipped another"] }),
        feed({ domain: "more.example.com" }),
      ],
    }),
  );
  expect(await screen.findByText(`${HOST} · not read yet`)).toBeInTheDocument();
  expect(screen.getByText("It could not be reached")).toBeInTheDocument();
  expect(screen.getByText(/^more\.example\.com · read /)).toBeInTheDocument();
  // The catalogs are folded, under a name of their own.
  await user.click(screen.getByText("Where these add-ons are listed"));
  const summary = screen.getByText("2 notes");
  const details = summary.closest("details")!;
  expect(details).not.toHaveAttribute("open");
  await user.click(summary);
  expect(details).toHaveAttribute("open");
  expect(within(details).getByText("Skipped one entry")).toBeVisible();
});

test("Refresh calls the route and shows what it returns", async () => {
  const { user, calls } = open(view({ available: [pack("a")] }), {
    "POST packs/refresh": () => view({ available: [pack("a"), pack("b")] }),
  });
  await screen.findByText("Name of a");
  await user.click(screen.getByRole("button", { name: "Refresh" }));
  expect(await screen.findByText("Name of b")).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST packs/refresh")).toHaveLength(1);
});

test("a refresh that fails says so", async () => {
  const { user } = open(view({ available: [pack("a")] }));
  await screen.findByText("Name of a");
  await user.click(screen.getByRole("button", { name: "Refresh" }));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByText("Name of a")).toBeInTheDocument();
});

test("Installed lists one row per pack with its version, description, status and what it adds, reaches and keeps", async () => {
  open(
    view({
      installed: [
        {
          name: "alpha",
          version: "0.2.0",
          description: "Does alpha things",
          enabled: true,
          state: "enabled",
          reason: null,
          removable: false,
          what: summary({ adds: { screens: 1 }, reaches: { hosts: [SITE] }, keeps: "restricted" }),
        },
        { name: "beta", version: null, description: "", enabled: false, state: "off", reason: null, removable: false, what: summary() },
        {
          name: "gamma",
          version: "1.0.0",
          description: "Needs more",
          enabled: true,
          state: "disabled",
          reason: "it needs a newer version of the app",
          removable: false,
          what: summary(),
        },
      ],
    }),
  );
  const alpha = await row("Alpha");
  expect(alpha).toHaveTextContent("Version 0.2.0");
  expect(alpha).toHaveTextContent("Does alpha things");
  expect(alpha).toHaveTextContent("On and running");
  expect(within(alpha).getByRole("list", { name: "Adds" })).toHaveTextContent("1 screen");
  expect(within(alpha).getByRole("list", { name: "What it can access" })).toHaveTextContent(`Websites: ${SITE}`);
  expect(alpha).toHaveTextContent("May store private material");
  expect(await row("Beta")).toHaveTextContent("Off");
  expect(await row("Gamma")).toHaveTextContent("Turned off because: it needs a newer version of the app");
  expect(screen.getAllByRole("listitem", { name: /^(Alpha|Beta|Gamma)$/ })).toHaveLength(3);
});

test("with nothing installed and nothing listed, the list says so", async () => {
  open(view());
  expect(await screen.findByText("No add-ons are listed yet.")).toBeInTheDocument();
});

test("text from a catalog is shown as text: markup stays literal and nothing in it becomes a link", async () => {
  open(
    view({
      available: [
        pack("risky", {
          name: "<i>Risky</i>",
          summary: `Does <b>bold</b> things. See ${LINK}`,
          publisher: "<u>Someone</u>",
          price: { model: "free", amount: null, currency: "USD", period: null, note: "<script>x</script>" },
          costs: [{ label: "<em>Work</em>", tokens: 100, usd: 0.5, account: true }],
        }),
      ],
      feeds: [feed({ notes: ["<b>note</b>"], error: "<b>bad</b>" })],
    }),
  );
  expect(await screen.findByText(`Does <b>bold</b> things. See ${LINK}`)).toBeInTheDocument();
  expect(screen.getByText("<i>Risky</i>")).toBeInTheDocument();
  expect(screen.getByText(/<u>Someone<\/u>/)).toBeInTheDocument();
  expect(screen.getByText(/<script>x<\/script>/)).toBeInTheDocument();
  expect(screen.getByText("<em>Work</em>: about $0.50")).toBeInTheDocument();
  expect(screen.getByText(/<b>bad<\/b>/)).toBeInTheDocument();
  const main = document.body;
  expect(main.querySelector("b, i, u, em, script")).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
});

test("the screen says when the add-ons can't be loaded and tries again", async () => {
  fakeApi({});
  renderApp(<Addons onBack={() => undefined} />);
  expect(await screen.findByText(/The add-ons couldn't be loaded\./)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
});

const SAVED = (needsRestart: boolean) => ({
  changes: [{ key: "workspace.plugins.enabled", before: [], after: ["beta"], was_default: true, is_default: false }],
  fingerprint: "fp-2",
  needs_restart: needsRestart,
});
const installedRows = (enabled: boolean): Packs["installed"] => [
  { name: "beta", version: "1.0.0", description: "", enabled, state: enabled ? "enabled" : "off", reason: null, removable: false, what: summary() },
];

test("an installed add-on that is off has Turn on as its one action: it acts at once with the fingerprint, and reads back with Undo", async () => {
  const calls = open(view({ installed: installedRows(false) }), {
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST packs/beta/on": () => SAVED(true),
    "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
  });
  const beta = await row("Beta");
  expect(within(beta).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Open Beta", "Turn on Beta"]);
  await calls.user.click(within(beta).getByRole("button", { name: "Turn on Beta" }));
  await waitFor(() => expect(calls.calls.find((c) => c.route === "POST packs/beta/on")?.body).toEqual({ fingerprint: "fp-1" }));
  expect(await screen.findByText("Turned on Beta.")).toBeInTheDocument();
  await calls.user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.calls.some((c) => c.route === "POST settings")).toBe(true));
  // Nothing restarts by itself.
  expect(calls.calls.some((c) => c.route === "POST restart")).toBe(false);
});

test("a turned-on add-on offers Turn off, and a catalog row that is installed but off has the button instead of the hint", async () => {
  const calls = open(
    view({ installed: installedRows(true), available: [pack("off", { installed_version: "1.0.0", enabled: false })] }),
    {
      "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
      "POST packs/beta/off": () => SAVED(false),
      "POST packs/off/on": () => SAVED(false),
    },
  );
  const off = await row("Name of off");
  await calls.user.click(within(off).getByRole("button", { name: "Turn on Name of off" }));
  await waitFor(() => expect(calls.calls.some((c) => c.route === "POST packs/off/on")).toBe(true));
  await calls.user.click(within(await row("Beta")).getByRole("button", { name: "Turn off Beta" }));
  await waitFor(() => expect(calls.calls.find((c) => c.route === "POST packs/beta/off")?.body).toEqual({ fingerprint: "fp-1" }));
  expect(await screen.findByText("Turned off Beta.")).toBeInTheDocument();
});

test("a refusal shows the server's words on the row", async () => {
  const calls = open(view({ installed: installedRows(false) }), {
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST packs/beta/on": () => new Refuse(409, "The settings changed. Try again."),
  });
  const beta = await row("Beta");
  await calls.user.click(within(beta).getByRole("button", { name: "Turn on Beta" }));
  expect(await within(beta).findByRole("alert")).toHaveTextContent("The settings changed. Try again.");
  expect(within(beta).getByRole("button", { name: "Turn on Beta" })).toBeEnabled();
});

test("turning an add-on on that needs a restart asks first, and never restarts by itself", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET packs": () => view({ installed: installedRows(false) }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST packs/beta/on": () => SAVED(true),
    "POST restart": () => ({ restarting: true }),
  });
  renderApp(
    <RestartProvider hellos={1}>
      <RestartNotice />
      <Addons onBack={() => undefined} />
    </RestartProvider>,
  );
  await user.click(within(await row("Beta")).getByRole("button", { name: "Turn on Beta" }));
  await waitFor(() => expect(document.querySelector(".restart-slot")).toHaveTextContent("Restart to finish this change?"));
  expect(screen.getByRole("button", { name: "Restart now" })).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
});

test("after Turn on the row says the add-on is on, and 'On after a restart' while it isn't running, with a way to restart", async () => {
  const user = userEvent.setup();
  let on = false;
  const calls = fakeApi({
    // The list reads which add-ons are on from the saved settings; the add-on isn't running until the restart.
    "GET packs": () => view({ installed: [{ ...installedRows(on)[0], state: "off" }] }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "GET status": () => ({ restart_needed: on ? "settings" : null, can_restart: true }),
    "POST packs/beta/on": () => {
      on = true;
      return SAVED(true);
    },
    "POST restart": () => ({ restarting: true }),
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Addons onBack={() => undefined} />
    </RestartProvider>,
  );
  const beta = await row("Beta");
  expect(beta).toHaveTextContent("Off");
  await user.click(within(beta).getByRole("button", { name: "Turn on Beta" }));
  await waitFor(() => expect(within(beta).getByRole("button", { name: "Turn off Beta" })).toBeInTheDocument());
  expect(beta).toHaveTextContent("On after a restart");
  // Asking to restart is the person's choice; nothing restarted by itself.
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
  await user.click(within(beta).getByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST restart")).toBe(true));
});

test("an add-on that is on and running says so, and one that is on but refused keeps its reason", async () => {
  open(
    view({
      installed: [
        { ...installedRows(true)[0], name: "running" },
        { ...installedRows(true)[0], name: "refused", state: "disabled", reason: "it needs a newer version of the app" },
      ],
    }),
  );
  expect(await row("Running")).toHaveTextContent("On and running");
  expect(await row("Refused")).toHaveTextContent("Turned off because: it needs a newer version of the app");
  expect(await row("Refused")).not.toHaveTextContent("On after a restart");
});

test("an installed add-on that is on but not running yet says it is on after a restart", async () => {
  open(
    view({
      installed: [{ ...installedRows(true)[0], state: "off" }],
      available: [pack("beta", { installed_version: "1.0.0", enabled: true })],
    }),
  );
  expect(await row("Name of beta")).toHaveTextContent("On after a restart");
});

test("turning on refetches the add-ons list so the row reads what was saved", async () => {
  const user = userEvent.setup();
  const calls = open(view({ installed: installedRows(false) }), {
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST packs/beta/on": () => SAVED(false),
  });
  const before = calls.calls.filter((c) => c.route === "GET packs").length;
  await user.click(within(await row("Beta")).getByRole("button", { name: "Turn on Beta" }));
  await waitFor(() => expect(calls.calls.filter((c) => c.route === "GET packs").length).toBeGreaterThan(before));
});

const INSTALLED = (name: string, version = "1.0.0") => ({ name, version, needs_restart: true });

test("an install the app takes in by itself asks for no restart: the row says nothing more and the waiting notice names the add-on", async () => {
  const user = userEvent.setup();
  let done = false;
  fakeApi({
    "GET packs": () => view({ available: [pack("tool", { installable: true, installed_version: done ? "1.0.0" : null })] }),
    "GET status": () => ({ restart_needed: null, can_restart: true, restart_for: [] }),
    "POST packs/tool/install": () => {
      done = true;
      return { name: "tool", version: "1.0.0", needs_restart: false, applying: true };
    },
  });
  renderApp(
    <RestartProvider hellos={1}>
      <RestartNotice />
      <Addons onBack={() => undefined} />
    </RestartProvider>,
  );
  const tool = await row("Name of tool");
  await install(user, tool, "Add Name of tool");
  await waitFor(() => expect(document.body).toHaveTextContent("Adding Name of tool…"));
  expect(within(tool).queryByText(/Restart, then turn it on/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Restart now" })).toBeNull();
});

test("Install first shows what the add-on will ask for, each group once, and installs nothing until its own Install", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET packs": () =>
      view({
        available: [
          pack("tool", {
            installable: true,
            what: {
              ...summary({
                adds: { ai_work: 2 },
                reaches: { hosts: ["api.example.com"], programs: ["checker"], sign_ins: ["your Print account"], keys: 1 },
                keeps: "restricted",
              }),
              reads: ["mail"],
              core_reads: ["coverage"],
              acts: 1,
            },
          }),
        ],
      }),
    "POST packs/tool/install": () => INSTALLED("tool"),
  });
  renderApp(<Addons onBack={() => undefined} />);
  const tool = await row("Name of tool");
  await user.click(within(tool).getByRole("button", { name: "Add Name of tool" }));
  const sheet = await screen.findByRole("dialog", { name: "Before you add Name of tool" });
  expect(calls.some((c) => c.route === "POST packs/tool/install")).toBe(false);
  const group = (key: string) => sheet.querySelector(`[data-permission-group=${key}]`) as HTMLElement;
  expect(within(group("stores")).getAllByRole("listitem").map((l) => l.textContent)).toEqual([
    "May store private material; only approved AI accounts can read it.",
    "Reads your mail once you sign in.",
    "Reads what today's briefing rests on.",
  ]);
  expect(within(group("reaches")).getAllByRole("listitem").map((l) => l.textContent)).toEqual([
    "Websites: api.example.com",
    "Programs on this computer: checker",
    "Runs 2 kinds of AI work on your own accounts, after you approve their cost.",
  ]);
  // What it will ask for later is named apart, with the words that installing grants none of it.
  expect(group("later")).toHaveTextContent("Installing grants none of these");
  expect(within(group("later")).getAllByRole("listitem").map((l) => l.textContent)).toEqual([
    "Signs in to: your Print account",
    "1 access key from you",
    "To carry out 1 kind of act for you (send, change or write) once you turn acting on, and only after your yes on each act.",
  ]);
  expect(sheet.querySelectorAll("[data-permission-group]")).toHaveLength(3);
  await user.click(within(sheet).getByRole("button", { name: "Add" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST packs/tool/install")).toHaveLength(1));
});

test("the cursor starts on the sheet's heading and Cancel installs nothing", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET packs": () => view({ available: [pack("tool", { installable: true })] }),
    "POST packs/tool/install": () => INSTALLED("tool"),
  });
  renderApp(<Addons onBack={() => undefined} />);
  const tool = await row("Name of tool");
  await user.click(within(tool).getByRole("button", { name: "Add Name of tool" }));
  const sheet = await screen.findByRole("dialog", { name: "Before you add Name of tool" });
  await waitFor(() => expect(within(sheet).getByRole("heading", { name: "Before you add Name of tool" })).toHaveFocus());
  await user.click(within(sheet).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls.some((c) => c.route === "POST packs/tool/install")).toBe(false);
});

test("an add-on that reaches and asks for nothing says so in one line and lists no empty group", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET packs": () => view({ available: [pack("tool", { installable: true })] }) });
  renderApp(<Addons onBack={() => undefined} />);
  await user.click(within(await row("Name of tool")).getByRole("button", { name: "Add Name of tool" }));
  const sheet = await screen.findByRole("dialog", { name: "Before you add Name of tool" });
  expect(sheet).toHaveTextContent("It uses no website or program, and asks for no sign-in, key or act.");
  expect(sheet.querySelector("[data-permission-group=reaches]")).toBeNull();
  expect(sheet.querySelector("[data-permission-group=later]")).toBeNull();
  expect(sheet.querySelectorAll("li")).toHaveLength(1); // only what it keeps
});

test("an add-on with a release has Install as its one action: it installs, then says a restart is needed and offers Restart now", async () => {
  const user = userEvent.setup();
  let done = false;
  const calls = fakeApi({
    "GET packs": () => view({ available: [pack("tool", { installable: true, installed_version: done ? "1.0.0" : null })] }),
    "GET status": () => ({ restart_needed: done ? "add-ons" : null, can_restart: true, restart_for: done ? ["add-ons"] : [] }),
    "POST packs/tool/install": () => {
      done = true;
      return INSTALLED("tool");
    },
    "POST restart": () => ({ restarting: true }),
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Addons onBack={() => undefined} />
    </RestartProvider>,
  );
  const tool = await row("Name of tool");
  expect(within(tool).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Add Name of tool"]);
  expect(within(tool).queryByRole("button", { name: /How to get/ })).toBeNull();
  await install(user, tool, "Add Name of tool");
  await waitFor(() => expect(calls.some((c) => c.route === "POST packs/tool/install")).toBe(true));
  const note = await within(tool).findByText(/Name of tool is installed\. Restart, then turn it on\./);
  expect(note).toBeInTheDocument();
  expect(within(tool).queryByRole("button", { name: "Add Name of tool" })).toBeNull();
  // The restart is the person's choice: nothing restarted by itself.
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
  await user.click(await within(tool).findByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST restart")).toBe(true));
});

test("an add-on that is installed (and off) stays in Available with its note and Restart now until the restart, though the list now holds it as installed", async () => {
  const user = userEvent.setup();
  let done = false;
  const installedTool: Packs["installed"] = [
    { name: "tool", version: "1.0.0", description: "", enabled: false, state: "off", reason: null, removable: true, what: summary() },
  ];
  const calls = fakeApi({
    "GET packs": () =>
      view({ available: [pack("tool", { installable: true, installed_version: done ? "1.0.0" : null })], installed: done ? installedTool : [] }),
    "GET status": () => ({ restart_needed: done ? "add-ons" : null, can_restart: true, restart_for: done ? ["add-ons"] : [] }),
    "POST packs/tool/install": () => {
      done = true;
      return INSTALLED("tool");
    },
    "POST restart": () => ({ restarting: true }),
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Addons onBack={() => undefined} />
    </RestartProvider>,
  );
  const tool = await row("Name of tool");
  await install(user, tool, "Add Name of tool");
  await waitFor(() => expect(calls.filter((c) => c.route === "GET packs").length).toBeGreaterThan(1));
  const stays = await row("Name of tool");
  expect(await within(stays).findByText(/Name of tool is installed\. Restart, then turn it on\./)).toBeInTheDocument();
  expect(within(stays).getByRole("button", { name: "Restart now" })).toBeInTheDocument();
});

test("the install note and its Restart now go once the app has restarted, and stay while the restart is still to come", async () => {
  const user = userEvent.setup();
  let installed = false;
  let instance = "first";
  const calls = fakeApi({
    "GET packs": () => view({ available: [pack("tool", { installable: true, installed_version: installed ? "1.0.0" : null })] }),
    "GET status": () => ({ restart_needed: installed ? "add-ons" : null, can_restart: true, restart_for: [] }),
    "GET runtime-config": () => ({ instance }),
    "POST packs/tool/install": () => {
      installed = true;
      return INSTALLED("tool");
    },
    "POST restart": () => ({ restarting: true }),
  });
  renderApp(
    <RestartProvider hellos={1} pollSeconds={0.05} doneSeconds={0.05}>
      <Addons onBack={() => undefined} />
    </RestartProvider>,
  );
  const tool = await row("Name of tool");
  await install(user, tool, "Add Name of tool");
  await within(tool).findByText(/Name of tool is installed\./);
  // Asking for the restart is not the restart: the note stays while the app is still on the same start.
  await user.click(await within(tool).findByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST restart")).toBe(true));
  await waitFor(() => expect(calls.filter((c) => c.route === "GET runtime-config").length).toBeGreaterThan(2));
  expect(within(tool).getByText(/Name of tool is installed\./)).toBeInTheDocument();
  const reads = calls.filter((c) => c.route === "GET packs").length;
  // The app answers as a new start: the note and its button are gone, and the list is read again.
  instance = "second";
  await waitFor(() => expect(within(tool).queryByText(/Name of tool is installed\./)).toBeNull());
  expect(within(tool).queryByRole("button", { name: "Restart now" })).toBeNull();
  await waitFor(() => expect(calls.filter((c) => c.route === "GET packs").length).toBeGreaterThan(reads));
});

test("after an install and its restart, Turn on on the same row says a restart is needed and offers its own Restart now", async () => {
  const user = userEvent.setup();
  let enabled = false;
  let instance = "first";
  const calls = fakeApi({
    "GET packs": () =>
      view({
        available: [pack("tool", { installable: true, installed_version: "1.0.0", enabled })],
        installed: [{ ...installedRows(enabled)[0], name: "tool", state: "off" }],
      }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "GET status": () => ({ restart_needed: "add-ons", can_restart: true, restart_for: [] }),
    "GET runtime-config": () => ({ instance }),
    "POST packs/tool/on": () => {
      enabled = true;
      return SAVED(true);
    },
    "POST restart": () => ({ restarting: true }),
  });
  renderApp(
    <RestartProvider hellos={1} pollSeconds={0.05} doneSeconds={0.05}>
      <Addons onBack={() => undefined} />
    </RestartProvider>,
  );
  // An add-on installed in an earlier start is listed under Installed, not again under Available.
  expect(screen.queryByRole("listitem", { name: "Name of tool" })).toBeNull();
  const tool = await row("Name of tool");
  // Nothing waits for a restart yet.
  expect(within(tool).queryByRole("button", { name: "Restart now" })).toBeNull();
  await user.click(within(tool).getByRole("button", { name: "Turn on Name of tool" }));
  await waitFor(() => expect(tool).toHaveTextContent("On after a restart"));
  expect(within(tool).queryByText(/is installed\. It is ready after a restart/)).toBeNull();
  // Turning on is not a restart: nothing restarted by itself, and the row has its own way to ask for one.
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
  await user.click(within(tool).getByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST restart")).toBe(true));
  instance = "second";
});

test("a refusal to install is the server's own words, with Install still there to try again", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET packs": () => view({ available: [pack("tool", { installable: true })] }),
    "POST packs/tool/install": () => new Refuse(409, "The file doesn't match the checksum, so it wasn't installed."),
  });
  renderApp(<Addons onBack={() => undefined} />);
  const tool = await row("Name of tool");
  await install(user, tool, "Add Name of tool");
  expect(await within(tool).findByRole("alert")).toHaveTextContent("The file doesn't match the checksum, so it wasn't installed.");
  expect(within(tool).getByRole("button", { name: "Add Name of tool" })).toBeEnabled();
  expect(calls.filter((c) => c.route === "POST packs/tool/install")).toHaveLength(1);
});

test("while an install runs the button says so and can't be pressed again", async () => {
  const user = userEvent.setup();
  let finish: () => void = () => undefined;
  const hold = new Promise<void>((resolve) => (finish = resolve));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const route = `${init?.method ?? "GET"} ${String(input).replace(/^api\//, "")}`;
      if (route === "POST packs/tool/install") {
        await hold;
        return new Response(JSON.stringify(INSTALLED("tool")), { status: 200, headers: { "content-type": "application/json" } });
      }
      if (route !== "GET packs" && String(input).includes("api/") && (init?.method ?? "GET") === "GET") return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
      const body = route === "GET packs" ? view({ available: [pack("tool", { installable: true })] }) : {};
      return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
    }),
  );
  renderApp(<Addons onBack={() => undefined} />);
  const tool = await row("Name of tool");
  await install(user, tool, "Add Name of tool");
  const busy = await within(tool).findByRole("button", { name: "Add Name of tool" });
  expect(busy).toHaveTextContent("Adding…");
  expect(busy).toBeDisabled();
  finish();
  expect(await within(tool).findByText(/is installed\./)).toBeInTheDocument();
});

test("an add-on with no release keeps the install text to copy, and has no Install button", async () => {
  open(view({ available: [pack("bare", { installable: false }), pack("unsaid")] }));
  for (const name of ["Name of bare", "Name of unsaid"]) {
    const bare = await row(name);
    expect(within(bare).getByRole("button", { name: `How to get ${name}` })).toBeInTheDocument();
    expect(within(bare).queryByRole("button", { name: /^Add/ })).toBeNull();
  }
});

test("after Remove succeeds, the refreshed add-on list no longer contains its row", async () => {
  const user = userEvent.setup();
  let removed = false;
  const packs = () =>
    view({
      available: [
        pack("mine", { installed_version: removed ? null : "1.0.0", enabled: false, removable: !removed }),
        pack("running", { installed_version: "1.0.0", enabled: true, removable: true }),
        pack("other", { installed_version: "1.0.0", enabled: false, removable: false }),
      ],
    });
  const calls = open(
    packs(),
    {
      "GET packs": () => packs(),
      "POST packs/mine/uninstall": () => {
        removed = true;
        return INSTALLED("mine");
      },
    },
  );
  // One the app installed has Remove whether it is on or off; one it did not install has no menu.
  expect(within(await row("Name of running")).getByRole("button", { name: "More actions for Name of running" })).toBeInTheDocument();
  expect(within(await row("Name of other")).queryByRole("button", { name: /More actions/ })).toBeNull();
  const mine = await row("Name of mine");
  const before = calls.calls.filter((call) => call.route === "GET packs").length;
  await user.click(within(mine).getByRole("button", { name: "More actions for Name of mine" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await user.click(await screen.findByRole("button", { name: "Remove it" }));
  await waitFor(() => expect(calls.calls.filter((call) => call.route === "GET packs").length).toBeGreaterThan(before));
  await waitFor(() => expect(screen.queryByRole("listitem", { name: "Name of mine" })).toBeNull());
});

test("on Installed, Remove is offered for an add-on the app installed, whether it is on or off", async () => {
  const user = userEvent.setup();
  let removed = false;
  const installed = () => [
    ...(removed ? [] : [{ ...installedRows(false)[0], name: "mine", removable: true }]),
    { ...installedRows(false)[0], name: "other", removable: false },
    { ...installedRows(true)[0], name: "on", removable: true },
  ];
  const calls = open(
    view({ installed: installed() }),
    {
      "GET packs": () => view({ installed: installed() }),
      "POST packs/mine/uninstall": () => {
        removed = true;
        return INSTALLED("mine");
      },
    },
  );
  expect(within(await row("Other")).queryByRole("button", { name: /More actions/ })).toBeNull();
  expect(within(await row("On")).getByRole("button", { name: "More actions for On" })).toBeInTheDocument();
  const before = calls.calls.filter((call) => call.route === "GET packs").length;
  await user.click(within(await row("Mine")).getByRole("button", { name: "More actions for Mine" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await user.click(await screen.findByRole("button", { name: "Remove it" }));
  await waitFor(() => expect(calls.calls.filter((call) => call.route === "GET packs").length).toBeGreaterThan(before));
  await waitFor(() => expect(screen.queryByRole("listitem", { name: "mine" })).toBeNull());
});

test("the introduction says installing happens here and that the app never takes payment", async () => {
  open(view());
  const intro = await screen.findByText(/Add-ons add a kind of work, such as publishing or social posts/);
  expect(intro).toHaveTextContent("then install it here");
  expect(intro).toHaveTextContent("never takes payment");
  expect(intro).not.toHaveTextContent("never installs");
});

describe("adding a catalog from the screen", () => {
  const SAVED_FEEDS = (before: string[], after: string[]) => ({
    changes: [{ key: "workspace.plugins.catalog.feeds", before, after, was_default: before.length === 0, is_default: false }],
    fingerprint: "fp-2",
    needs_restart: false,
  });
  const ADDRESS = "https://" + "catalog.example.com/packs.yaml";

  test("with no catalog listed the screen offers an address field, and the cursor stays on the heading", async () => {
    open(view({ feeds: [] }));
    expect(await screen.findByText(/There are no add-ons to install yet\./)).toBeInTheDocument();
    const field = await screen.findByLabelText("Address of the list");
    expect(field).not.toHaveFocus();
    expect(screen.getByRole("button", { name: "Add the list" })).toBeDisabled();
  });

  test("Add catalog saves the address, reads the catalog at once and lists its packs", async () => {
    let listed = false;
    const { calls, user } = open(view({ feeds: [] }), {
      "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
      "POST packs/catalogs": () => {
        listed = true;
        return SAVED_FEEDS([], [ADDRESS]);
      },
      "POST packs/refresh": () => view({ feeds: [feed({ address: ADDRESS, removable: true, domain: "catalog.example.com" })], available: [pack("tool", { installable: true })] }),
      "GET packs": () => (listed ? view({ feeds: [feed({ address: ADDRESS, removable: true })], available: [pack("tool", { installable: true })] }) : view({ feeds: [] })),
    });
    await user.type(await screen.findByLabelText("Address of the list"), ` ${ADDRESS}`);
    await user.click(screen.getByRole("button", { name: "Add the list" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST packs/refresh")).toBe(true));
    expect(calls.find((c) => c.route === "POST packs/catalogs")?.body).toEqual({ address: ADDRESS, fingerprint: "fp-1" });
    expect(await screen.findByText("Name of tool")).toBeInTheDocument();
    expect(screen.queryByLabelText("Address of the list")).toBeNull();
    expect(await screen.findByText("Added the list at catalog.example.com. Its add-ons are listed.")).toBeInTheDocument();
  });

  test("a catalog marked as the person's own is added with that mark, and its add-ons say they are not signed", async () => {
    let listed = false;
    const { calls, user } = open(view({ feeds: [] }), {
      "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
      "POST packs/catalogs": () => {
        listed = true;
        return SAVED_FEEDS([], [ADDRESS]);
      },
      "POST packs/refresh": () => view({ feeds: [feed({ address: ADDRESS, removable: true, signed: false, unsigned: true })], available: [pack("tool", { unsigned: true })] }),
      "GET packs": () => (listed ? view({ feeds: [feed({ address: ADDRESS, removable: true, signed: false, unsigned: true })], available: [pack("tool", { unsigned: true })] }) : view({ feeds: [] })),
    });
    await user.type(await screen.findByLabelText("Address of the list"), ADDRESS);
    await user.click(screen.getByRole("checkbox", { name: "This list is my own and isn't signed" }));
    await user.click(screen.getByRole("button", { name: "Add the list" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST packs/catalogs")?.body).toEqual({ address: ADDRESS, fingerprint: "fp-1", own: true }));
    expect(await screen.findByText("Not signed: anyone who can change this list can change what installs.")).toBeInTheDocument();
  });

  test("a signed catalog's add-ons show no warning", async () => {
    open(view({ feeds: [feed()], available: [pack("tool")] }));
    await screen.findByText("Name of tool");
    expect(screen.queryByText(/Not signed/)).toBeNull();
  });

  test("a refusal is shown in the server's words and what was typed stays", async () => {
    const { user } = open(view({ feeds: [] }), {
      "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
      "POST packs/catalogs": () => new Refuse(400, "Give the catalog's address, starting with https:// and no spaces."),
    });
    await user.type(await screen.findByLabelText("Address of the list"), "catalog.example.com");
    await user.click(screen.getByRole("button", { name: "Add the list" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("starting with https://");
    expect(screen.getByLabelText("Address of the list")).toHaveValue("catalog.example.com");
  });

  test("where catalogs are listed, another can be added, and one the person added can be taken off", async () => {
    const mine = feed({ address: ADDRESS, removable: true, domain: "catalog.example.com" });
    const shipped = feed({ address: "https://" + "built-in.example.com/packs.yaml", removable: false, domain: "built-in.example.com" });
    const { calls, user } = open(view({ feeds: [shipped, mine] }), {
      "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
      "POST packs/catalogs/remove": () => SAVED_FEEDS([ADDRESS], []),
      "POST packs/refresh": () => view({ feeds: [shipped] }),
    });
    await screen.findByText("built-in.example.com · read", { exact: false });
    expect(screen.queryByRole("button", { name: "Remove the list at built-in.example.com" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Add another list of add-ons" }));
    expect(await screen.findByLabelText("Address of the list")).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText("Address of the list")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Remove the list at catalog.example.com" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST packs/catalogs/remove")?.body).toEqual({ address: ADDRESS, fingerprint: "fp-1" }));
    expect(await screen.findByText("Took the list at catalog.example.com off.")).toBeInTheDocument();
  });
});

describe("a read token for a private release", () => {
  const TOKEN_ROUTES = (local = true) => ({
    "GET setup": () => ({ steps: [], finished: true, local, walkthrough: {} }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "GET status": () => ({ restart_needed: null, can_restart: true, restart_for: [] }),
  });
  const SAVED_TOKEN = {
    changes: [{ key: "workspace.plugins.catalog.release_tokens", before: {}, after: { "files.example.com": "file:/kept" }, was_default: true, is_default: false }],
    fingerprint: "fp-2",
    needs_restart: false,
  };
  const PRIVATE = () => pack("tool", { installable: true, release_host: "files.example.com" });

  test("a refusal that a token would fix offers Add a download access key in the row, and no other refusal does", async () => {
    const user = userEvent.setup();
    let answer: unknown = new Refuse(409, "The release file couldn't be read: it may be private.", { "X-Cockpit-Needs": "read-token" });
    fakeApi({ ...TOKEN_ROUTES(), "GET packs": () => view({ available: [PRIVATE()] }), "POST packs/tool/install": () => answer });
    renderApp(<Addons onBack={() => undefined} />);
    const tool = await row("Name of tool");
    expect(within(tool).queryByRole("button", { name: /Add a read token/ })).toBeNull();
    await install(user, tool, "Add Name of tool");
    expect(await within(tool).findByRole("button", { name: "Add a download access key for Name of tool" })).toBeInTheDocument();
    answer = new Refuse(409, "The file doesn't match the checksum, so it wasn't installed.");
    await install(user, tool, "Add Name of tool");
    expect(await within(tool).findByText(/doesn't match the checksum/)).toBeInTheDocument();
    expect(within(tool).queryByRole("button", { name: /Add a read token/ })).toBeNull();
  });

  test("on a local app the token is typed into a password box, sent apart, and Install can then be pressed again", async () => {
    const user = userEvent.setup();
    let kept = false;
    const calls = fakeApi({
      ...TOKEN_ROUTES(),
      "GET packs": () => view({ available: [PRIVATE()] }),
      "POST packs/tool/install": () =>
        kept ? INSTALLED("tool") : new Refuse(409, "The release file couldn't be read: it may be private.", { "X-Cockpit-Needs": "read-token" }),
      "POST packs/tool/token": () => {
        kept = true;
        return SAVED_TOKEN;
      },
    });
    renderApp(<Addons onBack={() => undefined} />);
    const tool = await row("Name of tool");
    await install(user, tool, "Add Name of tool");
    await user.click(await within(tool).findByRole("button", { name: "Add a download access key for Name of tool" }));
    expect(within(tool).getByText(/private files at files\.example\.com/)).toHaveTextContent("Enter a read-only access key for the add-on's private files at files.example.com (some sites call it a token). It is sent only to files.example.com.");
    const box = within(tool).getByLabelText("Download access key");
    expect(box).toHaveAttribute("type", "password");
    expect(box).toHaveFocus();
    await user.type(box, "typed-token");
    await user.click(within(tool).getByRole("button", { name: "Save access key" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST packs/tool/token")?.body).toEqual({ token: "typed-token", fingerprint: "fp-1" }));
    expect(await within(tool).findByText("Access key saved. Choose Install to retry.")).toBeInTheDocument();
    expect(within(tool).queryByRole("alert")).toBeNull();
    await install(user, tool, "Add Name of tool");
    await waitFor(() => expect(calls.filter((c) => c.route === "POST packs/tool/install")).toHaveLength(2));
    expect(JSON.stringify(calls.map((c) => c.body))).not.toContain("file:/kept");
  });

  test("Where it is kept instead sends a reference, and a hosted app offers only that", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      ...TOKEN_ROUTES(false),
      "GET packs": () => view({ available: [PRIVATE()] }),
      "POST packs/tool/install": () => new Refuse(409, "The read token for files.example.com isn't available.", { "X-Cockpit-Needs": "read-token" }),
      "POST packs/tool/token": () => SAVED_TOKEN,
    });
    renderApp(<Addons onBack={() => undefined} />);
    const tool = await row("Name of tool");
    await install(user, tool, "Add Name of tool");
    await user.click(await within(tool).findByRole("button", { name: "Add a download access key for Name of tool" }));
    const box = within(tool).getByLabelText("Download access key");
    await waitFor(() => expect(box).toHaveAttribute("type", "text"));
    expect(within(tool).queryByRole("button", { name: "Name where it is kept" })).toBeNull();
    await user.type(box, "RELEASE_TOKEN");
    await user.click(within(tool).getByRole("button", { name: "Save access key" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST packs/tool/token")?.body).toEqual({ reference: "env:RELEASE_TOKEN", fingerprint: "fp-1" }));
  });

  test("an entry with no release keeps its own install text", async () => {
    const user = userEvent.setup();
    fakeApi({ ...TOKEN_ROUTES(), "GET packs": () => view({ available: [pack("bare", { installable: false, release_host: null })] }) });
    renderApp(<Addons onBack={() => undefined} />);
    const bare = await row("Name of bare");
    expect(within(bare).queryByRole("button", { name: /Add|read token/ })).toBeNull();
    await user.click(within(bare).getByRole("button", { name: "How to get Name of bare" }));
    expect(await screen.findByText("install bare")).toBeInTheDocument();
  });
});

// ---- add-ons that come in one release file ----------------------------------------------------------------------

const FILE = "f".repeat(64);
const duo = (over: Partial<Pack> = {}, overB: Partial<Pack> = {}) => [
  pack("a", { file: FILE, installable: true, ...over }),
  pack("b", { file: FILE, installable: true, ...overB }),
];

test("entries that share one release file are one row, with each entry's own state under it", async () => {
  open(
    view({
      available: [
        pack("solo", { file: "e".repeat(64) }),
        ...duo(
          { installed_version: "1.0.0", enabled: true, signed_in: true },
          { installed_version: "1.0.0", enabled: false },
        ),
      ],
    }),
  );
  const group = await row("Name of a and Name of b");
  expect(within(group).getByText("Includes Name of a, Name of b")).toBeInTheDocument();
  expect(within(group).getByText("These 2 come in one file: installing or updating it covers all of them.")).toBeInTheDocument();
  // One heading for the file, the others beside it as their own rows; a lone entry stays a row of its own.
  expect(screen.getAllByRole("listitem", { name: "Name of a and Name of b" })).toHaveLength(1);
  expect(await row("Name of solo")).toBeInTheDocument();
  const a = await row("Name of a");
  expect(within(a).getByText(/Installed \(version 1\.0\.0\) and on/)).toBeInTheDocument();
  expect(within(a).getByText("Signed in")).toBeInTheDocument();
  const b = await row("Name of b");
  expect(within(b).getByText(/Installed \(version 1\.0\.0\) and off/)).toBeInTheDocument();
  expect(within(b).queryByText("Signed in")).toBeNull();
  expect(within(b).getByRole("button", { name: "Turn on Name of b" })).toBeInTheDocument();
  // Who made it and what it costs are said once, on the file's row.
  expect(within(group).getAllByText("Free")).toHaveLength(1);
});

test("a signed-in add-on that is on but not signed in says so", async () => {
  open(view({ available: duo({ installed_version: "1.0.0", enabled: true, signed_in: false }, { installed_version: "1.0.0" }) }));
  expect(within(await row("Name of a")).getByText("Not signed in yet")).toBeInTheDocument();
});

test("the file has one Install button for both entries, and installing it calls the install route once", async () => {
  const user = userEvent.setup();
  const calls = open(view({ available: duo() }), { "POST packs/a/install": () => INSTALLED("pack-duo") });
  const group = await row("Name of a and Name of b");
  const buttons = within(group).getAllByRole("button").map((b) => b.getAttribute("aria-label"));
  expect(buttons.filter((label) => label?.startsWith("Add"))).toEqual(["Add Name of a, Name of b"]);
  await install(user, group, "Add Name of a, Name of b");
  await waitFor(() => expect(calls.calls.filter((c) => c.route.startsWith("POST packs/")).map((c) => c.route)).toEqual(["POST packs/a/install"]));
});

test("removing one entry of a shared file says the file stays while another uses it, and asks for no restart", async () => {
  const user = userEvent.setup();
  const calls = open(
    view({
      available: duo(
        { installed_version: "1.0.0", enabled: false, removable: true },
        { installed_version: "1.0.0", enabled: false, removable: true },
      ),
    }),
    {
      "POST packs/a/uninstall": () => ({
        name: "pack-duo",
        version: "1.0.0",
        needs_restart: false,
        file_kept: true,
        still_used_by: ["b"],
      }),
    },
  );
  const a = await row("Name of a");
  await user.click(within(a).getByRole("button", { name: "More actions for Name of a" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await user.click(await screen.findByRole("button", { name: "Remove it" }));
  await waitFor(() => expect(calls.calls.some((c) => c.route === "POST packs/a/uninstall")).toBe(true));
  expect(await screen.findByText("Name of a is removed. The file stays because it is still in use by Name of b.")).toBeInTheDocument();
  expect(screen.queryByText(/Restart to finish/)).toBeNull();
});

test("on Installed, entries of one file are one row too, each with its own switch and Remove", async () => {
  const user = userEvent.setup();
  const calls = open(
    view({
      installed: [
        { ...installedRows(true)[0], name: "a", file: FILE, removable: true, signed_in: false },
        { ...installedRows(false)[0], name: "b", file: FILE, removable: true },
      ],
    }),
    { "POST packs/b/uninstall": () => ({ name: "pack-duo", version: "1.0.0", needs_restart: false, file_kept: true, still_used_by: ["a"] }) },
  );
  const group = await row("A and B");
  expect(within(group).getByText("Includes A, B")).toBeInTheDocument();
  expect(within(await row("A")).getByText("Not signed in yet")).toBeInTheDocument();
  expect(within(await row("A")).getByRole("button", { name: "Turn off A" })).toBeInTheDocument();
  expect(within(await row("B")).getByRole("button", { name: "Turn on B" })).toBeInTheDocument();
  expect(within(await row("A")).getByRole("button", { name: "More actions for A" })).toBeInTheDocument(); // on, and removable all the same
  await user.click(within(await row("B")).getByRole("button", { name: "More actions for B" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await user.click(await screen.findByRole("button", { name: "Remove it" }));
  await waitFor(() => expect(calls.calls.some((c) => c.route === "POST packs/b/uninstall")).toBe(true));
  expect(await screen.findByText("B is removed. The file stays because it is still in use by A.")).toBeInTheDocument();
});

test("what an install adds besides the add-on is listed before it is installed, and a library with no build for this computer is said", async () => {
  open(
    view({
      available: [
        pack("tool", { installable: true, libraries: [{ name: "layout-lib", version: "3.1.0" }, { name: "render-lib", version: "2.0.1" }] }),
        pack("stuck", { installable: false, library_problem: "Render-lib has no build for this computer, so this add-on can't be installed from here." }),
      ],
    }),
  );
  const tool = await row("Name of tool");
  const added = within(tool).getByRole("list", { name: "Also adds" });
  expect(within(added).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["layout-lib 3.1.0", "render-lib 2.0.1"]);
  expect(within(tool).getByText(/Removing the add-on takes out those nothing else uses\./)).toBeInTheDocument();
  const stuck = await row("Name of stuck");
  expect(within(stuck).getByText(/no build for this computer/)).toBeInTheDocument();
  expect(within(stuck).queryByRole("list", { name: "Also adds" })).toBeNull();
  expect(within(stuck).queryByRole("button", { name: /Add/ })).toBeNull();
});

test("an installed add-on carries the name its catalog gives it, so one add-on has one name across the lists", async () => {
  open(
    view({
      available: [pack("journey-mail", { name: "Example mail" })],
      installed: [{ name: "journey-mail", version: "1.0.0", description: "Reads mail", enabled: false, state: "off", reason: null, removable: false, what: summary() }],
    }),
  );
  const installed = await row("Example mail");
  expect(within(installed).getByRole("button", { name: "Turn on Example mail" })).toBeInTheDocument();
  expect(screen.queryByText("journey-mail")).toBeNull();
  expect(screen.queryByText("Journey mail")).toBeNull();
});

test("an add-on that is signed in is not asked for its keys", async () => {
  const keys = [{ plugin: "alpha", secrets: [{ secret: "client-id", where: "none" as const, name: null }] }];
  const on = (signed_in: boolean | null): S["InstalledPackView"] => ({ name: "alpha", version: "1.0.0", description: "", enabled: true, state: "enabled", reason: null, removable: false, what: summary(), signed_in });
  open(view({ installed: [on(true)] }), { "GET addon-secrets": () => keys, "GET setup": () => ({ local: true }) });
  await row("Alpha");
  expect(document.querySelector(".kept-secrets")).toBeNull();
});

test("an add-on that is on but not signed in is asked for its keys", async () => {
  const keys = [{ plugin: "alpha", secrets: [{ secret: "client-id", where: "none" as const, name: null }] }];
  const off: S["InstalledPackView"] = { name: "alpha", version: "1.0.0", description: "", enabled: true, state: "enabled", reason: null, removable: false, what: summary(), signed_in: false };
  open(view({ installed: [off] }), { "GET addon-secrets": () => keys, "GET setup": () => ({ local: true }) });
  await row("Alpha");
  await waitFor(() => expect(document.querySelector(".kept-secrets")).not.toBeNull());
});

test("each card is a name, one line, a status pill and one action, with the rest folded under Details; Available leaves out an add-on that is installed", async () => {
  open(
    view({
      available: [pack("fresh", { summary: "Reads your calendar." }), pack("mine", { installed_version: "1.0.0", enabled: true })],
      installed: [{ ...installedRows(true)[0], name: "mine", state: "enabled" }],
    }),
  );
  const fresh = await row("Name of fresh");
  expect(within(fresh).getByText("Not installed")).toBeInTheDocument();
  expect(within(fresh).getByText("Reads your calendar.")).toBeInTheDocument();
  // What it adds, reaches and keeps are inside a disclosure, closed until opened.
  const details = fresh.querySelector("details[data-pack-details]") as HTMLDetailsElement;
  expect(details).not.toBeNull();
  expect(details.open).toBe(false);
  expect(within(details).getByText("Details")).toBeInTheDocument();
  // The installed add-on is listed once.
  expect(screen.getAllByRole("listitem", { name: "Name of mine" })).toHaveLength(1);
  const mine = await row("Name of mine");
  expect(within(mine).getByText("Installed · On")).toBeInTheDocument();
});

test("Remove asks first, says what stays, and only removes when the person goes on", async () => {
  const user = userEvent.setup();
  const { calls } = open(
    view({
      available: [pack("mine", { installed_version: "1.0.0", enabled: false, removable: true })],
      installed: [{ ...installedRows(false)[0], name: "mine", state: "disabled", removable: true }],
    }),
    { "POST packs/mine/uninstall": () => ({ file_kept: false, still_used_by: [] }) },
  );
  const mine = await row("Name of mine");
  await user.click(within(mine).getByRole("button", { name: "More actions for Name of mine" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  const dialog = await screen.findByRole("dialog", { name: "Remove Name of mine?" });
  expect(dialog).toHaveTextContent("A backup is made first if backups are set up");
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(calls.some((c) => c.route === "POST packs/mine/uninstall")).toBe(false);
  await user.click(within(mine).getByRole("button", { name: "More actions for Name of mine" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await user.click(await screen.findByRole("button", { name: "Remove it" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST packs/mine/uninstall")).toBe(true));
});

test("Remove on an add-on that is on asks first, says it turns it off and can't be undone, then turns it off and removes it in one step with no Undo for the turn off", async () => {
  const user = userEvent.setup();
  const order: string[] = [];
  const calls = open(
    view({ installed: [{ ...installedRows(true)[0], name: "mine", removable: true }] }),
    {
      "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
      "POST packs/mine/off": () => {
        order.push("off");
        return SAVED(false);
      },
      "POST packs/mine/uninstall": () => {
        order.push("remove");
        return INSTALLED("mine");
      },
    },
  );
  await user.click(within(await row("Mine")).getByRole("button", { name: "More actions for Mine" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  const dialog = await screen.findByRole("dialog", { name: "Remove Mine?" });
  expect(dialog).toHaveTextContent("turns it off first");
  expect(dialog).toHaveTextContent("can't be undone");
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(order).toEqual([]);
  await user.click(within(await row("Mine")).getByRole("button", { name: "More actions for Mine" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await user.click(await screen.findByRole("button", { name: "Remove it" }));
  await waitFor(() => expect(order).toEqual(["off", "remove"]));
  expect(calls.calls.some((c) => c.route === "POST settings")).toBe(false);
  // The turn off says nothing of its own: an Undo of it would switch on what has just been taken away.
  expect(screen.queryByText("Turned off Mine.")).toBeNull();
  expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
});

test("Remove on an add-on that is on stops at the turn off when that is refused, and says why", async () => {
  const user = userEvent.setup();
  const calls = open(
    view({ installed: [{ ...installedRows(true)[0], name: "mine", removable: true }] }),
    {
      "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
      "POST packs/mine/off": () => new Refuse(409, "The settings changed. Try again."),
      "POST packs/mine/uninstall": () => INSTALLED("mine"),
    },
  );
  await user.click(within(await row("Mine")).getByRole("button", { name: "More actions for Mine" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await user.click(await screen.findByRole("button", { name: "Remove it" }));
  expect(await within(await row("Mine")).findByRole("alert")).toHaveTextContent("The settings changed. Try again.");
  expect(calls.calls.some((c) => c.route === "POST packs/mine/uninstall")).toBe(false);
});

test("an add-on to get says before Install that installing needs a restart, and an installed one shows its version", async () => {
  open(
    view({
      available: [pack("fresh", { installable: true })],
      installed: [{ name: "kept", description: "What kept does", enabled: true, state: "enabled", reason: null, version: "2.3.1", removable: false, what: summary() }],
    }),
  );
  const fresh = await row("Name of fresh");
  expect(fresh).toHaveTextContent("Ready a moment after it's installed");
  expect(within(fresh).getByRole("button", { name: "Add Name of fresh" })).toBeInTheDocument();
  expect((await screen.findAllByText(/Version 2\.3\.1/)).length).toBeGreaterThan(0);
});

test("when no catalog could be read the page shows one failed card with Try again that reads the catalogs again", async () => {
  const { calls, user } = open(view({ feeds: [feed({ error: "Offline: there is no internet connection", read_at: null })] }), {
    "POST packs/refresh": () => view({ available: [pack("back")] }),
  });
  await screen.findByText("No add-ons are listed: the list of add-ons couldn't be reached. Offline: there is no internet connection");
  await user.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST packs/refresh")).toBe(true));
  expect(await screen.findByText("Name of back")).toBeInTheDocument();
});

test("the catalogs are folded under a name of their own, and a catalog that couldn't be read says why in the warning itself (S-1349)", async () => {
  open(view({ feeds: [feed({ error: "Offline: there is no internet connection", read_at: null })] }));
  const warning = await screen.findByText("No add-ons are listed: the list of add-ons couldn't be reached. Offline: there is no internet connection");
  expect(warning.closest("[data-pack-catalog]")).toBeNull();
  const fold = document.querySelector("[data-pack-catalog]")!;
  expect(fold.querySelector("summary")).toHaveTextContent("Where these add-ons are listed");
  // Never the name of the fold for developers under it.
  expect(screen.queryAllByText("More settings").length).toBeLessThanOrEqual(1);
  expect(fold).not.toHaveAttribute("open");
});

test("an add-on that is on but that the app stopped says Stopped with why, offers Start again, and never a Turn off beside an Off mark", async () => {
  const stoppedRow = { ...installedRows(true)[0], state: "disabled", reason: "it kept failing" };
  const listed = { name: "listed", version: "1.0.0", description: "", enabled: true, state: "disabled", reason: "its stages can't be used here", removable: false, what: summary() };
  const calls = open(view({ installed: [stoppedRow, listed], available: [pack("listed", { installed_version: "1.0.0", enabled: true })] }), {
    "POST packs/beta/start-again": () => ({ name: "beta", running: true, needs_restart: false, applying: false, reason: null }),
    "POST packs/listed/start-again": () => ({ name: "listed", running: false, needs_restart: true, applying: false, reason: null }),
  });
  for (const [name, why] of [["Beta", "it kept failing"], ["Name of listed", "its stages can't be used here"]]) {
    const item = await row(name);
    expect(item).toHaveTextContent("Installed · Stopped");
    expect(item).not.toHaveTextContent("Installed · Off");
    expect(item).not.toHaveTextContent("Installed · On");
    expect(item).toHaveTextContent(`Turned off because: ${why}`);
    expect(within(item).queryByRole("button", { name: `Turn off ${name}` })).toBeNull();
    expect(within(item).queryByRole("button", { name: `Turn on ${name}` })).toBeNull();
    expect(within(item).getByRole("button", { name: `Start ${name} again` })).toBeInTheDocument();
  }
  await calls.user.click(within(await row("Beta")).getByRole("button", { name: "Start Beta again" }));
  await waitFor(() => expect(calls.calls.filter((c) => c.route === "POST packs/beta/start-again")).toHaveLength(1));
  expect(await screen.findByText("Beta is running again.")).toBeInTheDocument();
  await calls.user.click(within(await row("Name of listed")).getByRole("button", { name: "Start Name of listed again" }));
  expect(await screen.findByText("Name of listed starts again after a restart.")).toBeInTheDocument();
});

// The update of an add-on is one press on its row, and the row says where it stands until the new version runs.
const updatable = (id: string, extra: Partial<Pack> = {}) => pack(id, { installable: true, installed_version: "1.0.0", version: "1.1.0", update_ready: true, enabled: true, ...extra });
const running = (name: string, version: string): Packs["installed"][number] => ({ ...installedRows(true)[0], name, version, state: "enabled", enabled: true, reason: null });
const shown = (el: HTMLElement) => {
  const copy = el.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("details").forEach((d) => d.remove());
  return copy.textContent ?? "";
};

test("an update is the row's main button, with the version here and the one offered in sight, and the row follows it until the new version runs (S-2821)", async () => {
  let version = "1.0.0";
  let answer: () => void = () => {};
  let instance = "one";
  fakeApi({
    "GET packs": () =>
      version === "1.0.0"
        ? view({ available: [updatable("mail")], installed: [running("mail", "1.0.0")] })
        : view({ available: [pack("mail", { installed_version: "1.1.0", version: "1.1.0", enabled: true })], installed: [running("mail", "1.1.0")] }),
    "GET runtime-config": () => ({ instance }),
    "POST packs/mail/install": () => new Promise((resolve) => (answer = () => resolve({ name: "mail", version: "1.1.0", needs_restart: false, applying: true, libraries: [] }))),
  });
  renderApp(
    <RestartProvider hellos={0} pollSeconds={0.02}>
      <Addons />
    </RestartProvider>,
  );
  const user = userEvent.setup();
  const mail = await row("Name of mail");
  expect(shown(mail)).toContain("Update available: 1.0.0 → 1.1.0");
  const update = within(mail).getByRole("button", { name: "Update Name of mail to 1.1.0" });
  expect(update).toHaveAttribute("data-key", "primary");
  expect(mail.querySelectorAll('[data-key="primary"]')).toHaveLength(1);
  await user.click(update);
  await waitFor(() => expect(shown(mail)).toContain("Updating from 1.0.0 to 1.1.0…"));
  answer();
  // Installed, and the app is taking it in: the row still says so, and offers no second Update.
  await new Promise((done) => window.setTimeout(done, 60));
  expect(shown(mail)).toContain("Updating from 1.0.0 to 1.1.0…");
  expect(within(mail).queryByRole("button", { name: "Update Name of mail to 1.1.0" })).toBeNull();
  version = "1.1.0";
  instance = "two";
  expect(await screen.findByText("Name of mail is updated to 1.1.0.")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("listitem", { name: "Name of mail" })).toHaveTextContent("Version 1.1.0"));
  expect(screen.queryByText(/Updating from/)).toBeNull();
});

test("add-ons that come in one file have one Update between them (S-2821)", async () => {
  const { calls, user } = open(
    view({ available: [updatable("mail", { file: "f1" }), updatable("diary", { file: "f1" })], installed: [running("mail", "1.0.0"), running("diary", "1.0.0")] }),
    { "POST packs/mail/install": () => ({ name: "duo", version: "1.1.0", needs_restart: true, applying: null, libraries: [] }) },
  );
  const update = await screen.findByRole("button", { name: "Update Name of mail and Name of diary to 1.1.0" });
  expect(screen.getAllByRole("button", { name: /^Update / })).toHaveLength(1);
  expect(screen.getAllByText("Update available: 1.0.0 → 1.1.0")).toHaveLength(1);
  await user.click(update);
  await waitFor(() => expect(calls.filter((c) => c.route === "POST packs/mail/install")).toHaveLength(1));
  expect(await screen.findByText(/Version 1\.1\.0 of Name of mail and Name of diary is installed\. It runs after a restart\./)).toBeInTheDocument();
});

test("with everything listed installed and current the screen says so, never that nothing is listed (S-2821)", async () => {
  open(view({ available: [pack("mail", { installed_version: "1.0.0", enabled: true })], installed: [running("mail", "1.0.0")] }));
  expect(await screen.findByText("Every add-on listed is installed and up to date.")).toBeInTheDocument();
  expect(screen.queryByText("No add-ons are listed yet.")).toBeNull();
});
