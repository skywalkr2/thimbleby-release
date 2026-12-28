// What the page keeps of a write once it is sent: never a value (S-2881), and never as another write's (S-2882).
import { QueryClient } from "@tanstack/react-query";
import { answeredWrites, api, ApiError, savedBefore } from "./api";
import { justDone, runWrite } from "./write";

afterEach(() => {
  vi.unstubAllGlobals();
  answeredWrites.entries.length = 0;
});

const answers = (make: (url: string) => Response) => vi.stubGlobal("fetch", vi.fn(async (url: string) => make(String(url))));
const refuses = () => answers(() => Response.json({ detail: "No." }, { status: 409, headers: { "X-Cockpit-Needs": "look-again" } }));
const TYPED = "a-made-up-key-0626";
const lastSent = () => answeredWrites.entries.at(-1)?.sent ?? null;

/** A wait a test ends. */
function held() {
  let release = () => undefined as void;
  const promise = new Promise<void>((resolve) => (release = resolve));
  return { promise, release };
}

test("neither the list of saves nor a refusal holds a key that was typed", async () => {
  const saves: (() => Promise<unknown>)[] = [
    () => api.setBackupKey({ value: TYPED, fingerprint: "f" }),
    () => api.giveAddonSecret("example", "account", { value: TYPED, fingerprint: "f" }),
    () => api.setNotifyWebhook({ value: TYPED, fingerprint: "f" }),
  ];
  for (const save of saves) {
    answers(() => Response.json({}));
    await save();
    expect(JSON.stringify(answeredWrites)).not.toContain(TYPED);
    const saved = lastSent();
    refuses();
    const refused = (await save().catch((e: unknown) => e)) as ApiError;
    expect(refused).toBeInstanceOf(ApiError);
    expect(JSON.stringify({ ...refused })).not.toContain(TYPED);
    // The same thing sent again is still known as the same.
    expect(refused.sent).toBe(saved);
  }
  expect(answeredWrites.entries).toHaveLength(saves.length);
});

test("one letter, another address or another version is another write, and the fields changed are still known", async () => {
  answers(() => Response.json({}));
  const sends = [
    () => api.saveMe("Ada"),
    () => api.saveMe("Adb"),
    () => api.saveMe("Ada", "Home"),
    () => api.retry("A"),
    () => api.retry("B"),
  ];
  const sent = [];
  for (const send of sends) {
    await send();
    sent.push(lastSent());
  }
  expect(new Set(sent).size).toBe(sends.length);
  expect(savedBefore(sent[0])).toBe(false); // it rests on no version, so nothing came between
});

test("a save answers only for what it sent itself, also when another is out and answers first", async () => {
  const client = new QueryClient();
  answers(() => Response.json({}));
  const wait = held();
  const first = runWrite(client, async () => { await wait.promise; await api.retry("A"); }, { once: "a", touches: [] });
  await runWrite(client, () => api.retry("B"), { once: "b", touches: [] });
  const sentB = lastSent();
  wait.release();
  await first;
  const sentA = lastSent();
  expect(justDone(client, "b", sentB)).toBe(true);
  expect(justDone(client, "a", sentB)).toBe(false);
  // The other had answered by then, so what the first sent after its wait could only be its own.
  expect(justDone(client, "a", sentA)).toBe(true);
  expect(justDone(client, "b", sentA)).toBe(false);
});

test("an act of two requests knows both, and one that can't be told apart from another's is nobody's", async () => {
  const client = new QueryClient();
  answers(() => Response.json({}));
  const sent: (string | null)[] = [];
  const two = async () => { await api.retry("A"); sent.push(lastSent()); await api.retry("B"); sent.push(lastSent()); };
  await runWrite(client, two, { once: "two", touches: [] });
  expect(sent.map((s) => justDone(client, "two", s))).toEqual([true, true]);
  const wait = held();
  const other = runWrite(client, () => wait.promise, { once: "other", touches: [] });
  sent.length = 0;
  await runWrite(client, two, { once: "again", touches: [] });
  wait.release();
  await other;
  // A refusal of the second is then said rather than kept back.
  expect(sent.map((s) => justDone(client, "again", s))).toEqual([true, false]);
  expect(sent.map((s) => justDone(client, "other", s))).toEqual([false, false]);
});

test("a save that failed is out no more, so the next one's later requests are its own", async () => {
  const client = new QueryClient();
  refuses();
  await expect(runWrite(client, () => api.retry("A"), { once: "a", touches: [] })).rejects.toThrow();
  answers(() => Response.json({}));
  await runWrite(client, async () => { await Promise.resolve(); await api.retry("B"); }, { once: "b", touches: [] });
  expect(justDone(client, "b", lastSent())).toBe(true);
});
