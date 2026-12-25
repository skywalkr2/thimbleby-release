import { accountName, coreServiceWord, serviceKey } from "./account-name";

// S-1192: a built-in mailbox and a built-in calendar link are named by the wording sheet's word, and two different core services are
// never numbered together, while two accounts of one add-on still are.
const account = (key: string, connector: string, label = "") => ({ key, name: key, connector, sources: [{ label }] }) as never;
const words = { single: (s: string) => `Your ${s} account`, numbered: (s: string, n: number) => `Your ${s} account (${n})`, fallback: "Your account" };
const sheet = { has: (k: string) => k === "account_today.core.mailbox" || k === "account_today.core.calendar", t: (k: string) => (k.endsWith("mailbox") ? "mailbox" : "calendar link") };

test("two different core services are each named once by their own word, with no number", () => {
  const mail = account("a", "mailbox");
  const calendar = account("b", "calendar");
  const all = [mail, calendar];
  const same = (x: ReturnType<typeof account>) => all.filter((y: { connector: string }) => serviceKey(y.connector) === serviceKey((x as { connector: string }).connector));
  expect(accountName(mail, coreServiceWord("mailbox", sheet), same(mail), words)).toBe("Your mailbox account");
  expect(accountName(calendar, coreServiceWord("calendar", sheet), same(calendar), words)).toBe("Your calendar link account");
});

test("a core connector the sheet has no word for falls back, and an add-on connector gives no core word", () => {
  expect(coreServiceWord("feed", sheet)).toBe("");
  expect(coreServiceWord("mail/inbox", sheet)).toBe("");
  expect(accountName(account("a", "feed"), "", [account("a", "feed")], words)).toBe("Your account");
});

test("two accounts of one add-on are still numbered", () => {
  const a = account("a", "mail/inbox");
  const b = account("b", "mail/calendar");
  const same = [a, b].filter((y) => serviceKey((y as unknown as { connector: string }).connector) === "mail");
  expect(same).toHaveLength(2);
  expect(accountName(b, "Example Mail", same, words)).toBe("Your Example Mail account (2)");
});

test("several accounts of one service are named by their address, then their label, and numbered only when neither tells them apart (S-1368)", () => {
  const mk = (key: string, address: string, label: string) => ({ key, name: key, connector: "mail/inbox", sources: [{ label, account: address }] }) as never;
  const a = mk("a", "avery.lane@example.com", "Your inbox");
  const b = mk("b", "robin.hart@example.com", "Your inbox");
  expect(accountName(a, "Example Mail", [a, b], words)).toBe("avery.lane@example.com");
  const same = [mk("c", "", "Your inbox"), mk("d", "", "Your inbox")];
  expect(accountName(same[1], "Example Mail", same, words)).toBe("Your Example Mail account (2)");
});

test("connections with no account are named by the names the person gave them, and numbered only when those are the same (S-2432)", () => {
  const mk = (key: string, label: string) => ({ key, name: label, connector: "calendar", sources: [{ label, account: null }] }) as never;
  const two = [mk("source:a", "Races"), mk("source:b", "Holidays")];
  expect(two.map((a) => accountName(a, "calendar link", two, words))).toEqual(["Races", "Holidays"]);
  const same = [mk("source:a", "Calendar at x.example.com"), mk("source:b", "Calendar at x.example.com")];
  expect(same.map((a) => accountName(a, "calendar link", same, words))).toEqual(["Your calendar link account (1)", "Your calendar link account (2)"]);
});
