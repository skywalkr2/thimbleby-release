import type { S } from "./api";
import { connectionCards, partRank } from "./connection-cards";
import { accountStates } from "./connections";

type Source = S["WatchSourceView"];
const source = (id: string, over: Partial<Source> = {}): Source =>
  ({ id, label: `Source ${id}`, connector: "pack/mail", connector_label: "Example mail", enabled: true, every_minutes: 15, items: 1, last: null, read_at: null, failures: 0, problem: null, reads: ["mail"], ...over }) as Source;
const ALEX = "alex@example.com";
const BLAKE = "blake@example.com";

test("one card for each account, its connections as its parts: mail, then mail the person sent, then mail they deleted, then calendars", () => {
  const cards = connectionCards([
    source("cal", { account: ALEX, reads: ["calendar"] }),
    source("deleted", { account: ALEX, role: "deleted" }),
    source("sent", { account: ALEX, author: "PER-1" }),
    source("in", { account: ALEX }),
    source("other", { account: BLAKE }),
  ]);
  expect(cards.map((c) => c.key)).toEqual([ALEX, BLAKE]);
  expect(cards[0].sources.map((s) => s.id)).toEqual(["in", "sent", "deleted", "cal"]);
  expect(cards[0].service).toBe("Example mail");
  expect(cards[0].address).toBe(ALEX);
  expect(partRank(source("x", { reads: ["calendar"] }))).toBe(3);
});

test("an account that needs the person is the first card, the others keep their order", () => {
  const cards = connectionCards([
    source("a", { account: ALEX, account_state: "signed_in" }),
    source("b", { account: BLAKE, account_state: "expired" }),
  ]);
  expect(cards.map((c) => c.key)).toEqual([BLAKE, ALEX]);
  expect(cards[0].state?.need).toBe("again");
});

test("a mailbox the app reads itself is its own card by its name; folders and feeds share one card at the end", () => {
  const cards = connectionCards([
    source("folder", { reads: [], connector: "folder", connector_label: "A folder" }),
    source("box", { connector: "mailbox", connector_label: "A mailbox", label: "Work mail" }),
    source("feed", { reads: [], connector: "feed", connector_label: "A feed" }),
  ]);
  expect(cards.map((c) => [c.name, c.kind])).toEqual([["Work mail", "account"], ["", "other"]]);
  expect(cards[1].sources.map((s) => s.id)).toEqual(["folder", "feed"]);
});

test("the sides of an account are its connections' sides, each once, in the order kept", () => {
  const [card] = connectionCards([source("a", { account: ALEX, sides: ["P1", "P2"] }), source("b", { account: ALEX, sides: ["P2", "P3"], reads: ["calendar"] })]);
  expect(card.sides).toEqual(["P1", "P2", "P3"]);
});

test("a signed-in account that reads nothing yet is a card of its own, found by its address in any case", () => {
  const signIn = { name: "pack/account", label: "Example mail", status: "signed_in", ready: true, several: true, accounts: [{ key: "k1", address: ALEX, status: "signed_in" }, { key: "k2", address: BLAKE.toUpperCase(), status: "signed_in" }] } as unknown as S["SignInView"];
  const cards = connectionCards([source("a", { account: BLAKE })], [signIn]);
  expect(cards.map((c) => c.key)).toEqual([BLAKE, ALEX]);
  expect(cards[0].signedIn?.key).toBe("k2");
  expect(cards[1].sources).toEqual([]);
});

test("two calendars added by link with the same name are two cards, each with its own sides and its own state, told apart in words (S-2432)", () => {
  const link = (id: string, over: Partial<Source>) => source(id, { label: "Calendar at calendar.example.com", connector: "calendar", connector_label: "Calendar link", reads: ["calendar"], ...over });
  const all = [link("one", { sides: ["P1"], read_at: "2026-12-01T08:00:00Z", last: { outcome: "ok" } as never }), link("two", { sides: ["P2"], last: { outcome: "failed" } as never })];
  const cards = connectionCards(all, [], (name, n) => `${name} (${n})`);
  expect(cards.map((c) => c.sources.map((s) => s.id))).toEqual([["one"], ["two"]]);
  expect(new Set(cards.map((c) => c.key)).size).toBe(2);
  expect(cards.map((c) => c.name)).toEqual(["Calendar at calendar.example.com", "Calendar at calendar.example.com (2)"]);
  expect(cards.map((c) => c.sides)).toEqual([["P1"], ["P2"]]);
  expect(cards.map((c) => c.state?.fare)).toEqual(["read", "failed"]);
  // The header names and counts them as the cards do.
  expect(accountStates(all, (name, n) => `${name} (${n})`).map((a) => [a.key, a.name])).toEqual(cards.map((c) => [c.key, c.name]));
});

test("a connection named like an account's address is not that account (S-2432)", () => {
  const cards = connectionCards([source("in", { account: ALEX }), source("own", { label: ALEX, connector: "mailbox" })]);
  expect(cards.map((c) => c.sources.map((s) => s.id))).toEqual([["in"], ["own"]]);
});

test("a connection switched off keeps its place in the count, so a name on its card is the name in the header (S-2432)", () => {
  const all = [source("a", { label: "Shared", connector: "mailbox", enabled: false }), source("b", { label: "Shared", connector: "mailbox" })];
  const numbered = (name: string, n: number) => `${name} (${n})`;
  expect(connectionCards(all, [], numbered).map((c) => c.name)).toEqual(["Shared", "Shared (2)"]);
  expect(accountStates(all, numbered).map((a) => a.name)).toEqual(["Shared (2)"]);
});
