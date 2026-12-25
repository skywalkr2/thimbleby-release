import { expect, test } from "vitest";
import en from "../wording/en.json";
import { readableMessage } from "./message-text";

const words = en as Record<string, string>;
const t = (key: string, vars: Record<string, string> = {}) => (words[key] ?? key).replace(/\{(\w+)\}/g, (_, name: string) => vars[name] ?? "");
// Made-up addresses are built from parts, so none is written out whole.
const WEB = "https" + "://";
const TRACK = `${WEB}click.mailer.shop.example/f/a/hHQWabcdefghijklmnopqrstuvwxyz0123456789?epic_creator_id=585f`;

test("every address becomes link to its real domain, in the place it stood, and the words around it are exactly as sent", () => {
  const text = `Hello  there,\nShop the sale: ${TRACK} today.\n[${TRACK}]\n(${TRACK})\nSee <${TRACK}> now`;
  const out = readableMessage(text, t);
  expect(out).toBe("Hello  there,\nShop the sale: link to click.mailer.shop.example today.\n[link to click.mailer.shop.example]\n(link to click.mailer.shop.example)\nSee <link to click.mailer.shop.example> now");
  expect(out).not.toContain("http");
});

test("an address wrapped over lines is one link, up to the bracket that closes it, and the next line of words stays", () => {
  const wrapped = `Order now [${WEB}click.mailer.shop.example/f/a/hHQWabcdefghijklmnopqrstuvwxyz0123456789-\nabcdefghijklmnopqrstuvwxyz0123456789zz\nshortend]\nThanks for shopping\nwith us`;
  expect(readableMessage(wrapped, t)).toBe("Order now [link to click.mailer.shop.example]\nThanks for shopping\nwith us");
  const bare = `${WEB}track.shop.example/abcdefghijklmnopqrstuvwxyz0123456789\nThanks`;
  expect(readableMessage(bare, t)).toBe("link to track.shop.example\nThanks");
});

test("a message keeps its own words after a link: only a wrapped address or a bracketed one reaches onto the next line", () => {
  const link = "link to shop.example";
  expect(readableMessage(`Unsubscribe: ${WEB}shop.example/unsub\nYou're receiving this because you ordered.`, t)).toBe(`Unsubscribe: ${link}\nYou're receiving this because you ordered.`);
  expect(readableMessage(`Track it: ${WEB}carrier.example/track\n9400111899223197428490\nThanks`, t)).toBe("Track it: link to carrier.example\n9400111899223197428490\nThanks");
  expect(readableMessage(`(details at ${WEB}shop.example/o/1\nbelow)`, t)).toBe(`(details at ${link}\nbelow)`);
  expect(readableMessage(`See ${WEB}shop.example/x\nDon't reply to this message.`, t)).toBe(`See ${link}\nDon't reply to this message.`);
  expect(readableMessage(`(${WEB}shop.example/o/1\nabcd?e=1\nf)\nThanks`, t)).toBe(`(${link})\nThanks`);
  const cut = `${WEB}shop.example/` + "a".repeat(55);
  expect(cut.length).toBe(76);
  expect(readableMessage(`Go: ${cut}\nbcdefghijklmnopqrstuvwxyz0123\nThanks`, t)).toBe(`Go: ${link}\nThanks`);
});
