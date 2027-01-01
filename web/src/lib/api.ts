// The API client. Types come from the server's OpenAPI schema (npm run gen:api), so a changed field fails the build.
// Paths are relative: the page's <base> points at the configured base path, so the same build works under any path.
import { answerBody, noteBody, pastedIn, type Said } from "./own-words";
import { tagRead } from "./read-version";
import { goesFirst, isFirstScreenRead, noteFirstScreenRead, waitForFirstScreen } from "./read-order";
import type { components } from "../api/schema";
import { trackRequest } from "./ready";
import { authHeaders, sessionKnown, sessionReady } from "./session";

export type S = components["schemas"];

/** What one press of Hand in says of itself (the first line of its request, `api/schemas.py` `HandInSheet`): the words the person typed,
 * what they brought in, whether they said they wrote what they handed in, and the sheet's own mark. */
export interface HandInSheet {
  note: string;
  pasted: string;
  mine?: boolean;
  /** The note holds words they pasted and handed in as theirs. */
  brought?: boolean;
  data_level?: "open" | "internal" | "restricted";
  project?: string;
  key?: string;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
    /** What the server says would fix it, when it says (the `X-Cockpit-Needs` header): "read-token". */
    public needs: string | null = null,
    /** The setting a refused form is about (the `X-Cockpit-Field` header), so the reason is shown beside it. */
    public field: string | null = null,
    /** What the refused write sent (`sentAs`), to tell a second press of the same thing from a save of something new. */
    public sent: string | null = null,
    /** Refused because it changed meanwhile, and the change that came first was one made here (`savedBefore`), not somewhere else. */
    public own = false,
  ) {
    super(detail || `HTTP ${status}`);
  }
}

/** Words a web framework or proxy answers with by itself; they say nothing a person can use, so they are never shown. */
const STOCK_WORDS = new Set(["Not Found", "Method Not Allowed", "Bad Request", "Forbidden", "Unauthorized", "Internal Server Error"]);

/** The server's own words for a refusal, only when it meant them for a person: never for a fault on its side (5xx) and
 *  never its stock words. A 401 is always the wording sheet's sign-in message. Everything else falls to the plain message from the wording sheet. */
function wordsFor(status: number, detail: string): string {
  return status >= 500 || status === 401 || STOCK_WORDS.has(detail.trim()) ? "" : detail;
}

/** Seconds a request waits for an answer: the runtime config's `request_timeout_seconds` and, for the few calls that wait
 *  on purpose, its `long_request_timeout_seconds`. The defaults hold until the runtime config has been read. */
let waits = { seconds: 30, longSeconds: 300 };

export function setRequestTimeouts(seconds: number, longSeconds: number): void {
  waits = { seconds, longSeconds };
}

/** What a write is refused with when its answer didn't come in time (`ApiError.needs`): the server may still be working on it, so it is never
 * said to have failed. A read that runs out has only failed. */
export const MAY_STILL_FINISH = "may-still-finish";

/** The request header that tells the server a read was started by the page itself (a stream event's refetch), not by the person. */
export const BACKGROUND_READ_HEADER = "X-Thimbleby-Read";

/** One write of `runWrite`: what its requests are known by, so two writes that are out together never answer for each other. */
export type Writer = object;

const writersOut = new Set<Writer>();
let writerNow: Writer | null = null;

/** Runs `start` with every request it begins at once marked as this write's own. A request the write makes later, after a wait, carries no
 * mark; it is this write's when no other is out, and nobody's when several are, so what it was refused for is then said, never kept back. */
export function asWriter<R>(writer: Writer, start: () => R): R {
  const before = writerNow;
  writerNow = writer;
  try {
    return start();
  } finally {
    writerNow = before;
  }
}

/** Says that a write is out, until the function it returns is called. */
export function writerOut(writer: Writer): () => void {
  writersOut.add(writer);
  return () => void writersOut.delete(writer);
}

const writerOfThis = (): Writer | null => writerNow ?? (writersOut.size === 1 ? [...writersOut][0] : null);

let backgroundScope = 0;

/** Runs `start` with every read it begins at once marked as a background read (the page's own refresh after a stream event). The mark
 * is taken in `send` before its first wait, so it covers the reads the call starts synchronously; a read started later is not marked. */
export function asBackground<R>(start: () => R): R {
  backgroundScope += 1;
  try {
    return start();
  } finally {
    backgroundScope -= 1;
  }
}

type Method = "GET" | "POST" | "PUT" | "DELETE";

async function send<T>(method: Method, path: string, init: RequestInit, long = false): Promise<T> {
  if (method === "GET" && backgroundScope > 0) init = { ...init, headers: { ...(init.headers as Record<string, string> | undefined), [BACKGROUND_READ_HEADER]: "background" } };
  // Reads are tracked by the query cache (first reads only, see ready.ts); a write holds the page's ready mark until it answers.
  const done = method === "GET" ? () => undefined : trackRequest();
  const writer = method === "GET" ? null : writerOfThis();
  try {
    return await sendTracked<T>(method, path, init, long, writer);
  } finally {
    done();
  }
}

async function sendTracked<T>(method: Method, path: string, init: RequestInit, long: boolean, writer: Writer | null): Promise<T> {
  // While Today's first screen is read, the other reads wait for it (read-order.ts); the first screen's own go straight in. The first
  // screen's reads are noted before the sign-in is waited for, so the others see them on their way.
  const firstDone = method === "GET" && isFirstScreenRead(path) ? noteFirstScreenRead() : null;
  try {
    if (!sessionKnown()) await sessionReady();
    if (method === "GET" && !goesFirst(path)) await waitForFirstScreen();
    return await sendWaited<T>(method, path, init, long, writer);
  } finally {
    firstDone?.();
  }
}

async function sendWaited<T>(method: Method, path: string, init: RequestInit, long: boolean, writer: Writer | null): Promise<T> {
  // A request that never answers ends as a refusal with no words of its own, so the screen says its plain message; a write also says it may
  // still finish.
  const limit = long ? waits.longSeconds : waits.seconds;
  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), limit * 1000);
  try {
    return await exchange<T>(method, path, init, stop.signal, writer);
  } catch (err) {
    if (stop.signal.aborted) throw new ApiError(408, "", method === "GET" ? null : MAY_STILL_FINISH);
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * The record kinds each write's answer named (the server's `X-Changed-Kinds`, S-0424), in order, so a write that names
 * nothing itself reads again only the screens that show what it changed. `kinds` is null when an answer named nothing
 * (an older server). Writes that ran side by side may share kinds; that only reads a little more.
 */
export const answeredWrites = { seq: 0, entries: [] as { seq: number; kinds: string[] | null; position: number | null; sent?: string | null; writer?: Writer | null }[] };

/** Two numbers of this page's own, so a print of what was sent says nothing outside it. */
const SALT = [Math.random(), Math.random()].map((n) => Math.floor(n * 2 ** 32));

/** A print of a text, to tell two apart without keeping either: 53 bits of it (cyrb53) for each number of the salt. */
function printOf(text: string): string {
  return SALT.map((salt) => {
    let a = 0xdeadbeef ^ salt;
    let b = 0x41c6ce57 ^ salt;
    for (let i = 0; i < text.length; i++) {
      const code = text.charCodeAt(i);
      a = Math.imul(a ^ code, 2654435761);
      b = Math.imul(b ^ code, 1597334677);
    }
    a = Math.imul(a ^ (a >>> 16), 2246822507) ^ Math.imul(b ^ (b >>> 13), 3266489909);
    b = Math.imul(b ^ (b >>> 16), 2246822507) ^ Math.imul(a ^ (a >>> 13), 3266489909);
    return (4294967296 * (2097151 & b) + (a >>> 0)).toString(36);
  }).join(".");
}

interface Parts {
  record: string;
  version: number;
  fields: string[];
}

/** What a write sent, as far as it is kept: a print of where it went and its whole body, the version it rests on included, and the record, the
 * version and the names of the fields it changes. Never a value: what was sent can hold a key the person typed (S-2881). Null for a file,
 * whose bytes are not compared. */
const sentAs = (method: string, path: string, body: unknown): string | null =>
  body === undefined || body === null || typeof body === "string" ? JSON.stringify({ print: printOf(`${method} ${path} ${body ?? ""}`), parts: partsSent(path, body ?? "") }) : null;

const partsOf = (sent: string): Parts | null => (JSON.parse(sent) as { parts: Parts | null }).parts;

/** The record a write is about, the version it rests on and what it changes, read from what is sent. */
function partsSent(path: string, text: string): Parts | null {
  try {
    const body = JSON.parse(text) as Record<string, unknown>;
    // What someone is on a side is one thing per person and side, so the whole address names it.
    const record = typeof body.id === "string" ? body.id : path.startsWith("sides/") ? path : path.split("/").length > 2 ? decodeURIComponent(path.split("/")[1]) : null;
    if (record === null || typeof body.read_version !== "number") return null;
    const said = (body.fields && typeof body.fields === "object" ? body.fields : body) as Record<string, unknown>;
    const fields = Object.keys(said)
      .filter((name) => name !== "read_version" && !(said === body && said[name] === null))
      // A to-do's owners are a list on the to-do and one person on its promise: the same thing.
      .map((name) => (name === "owner" ? "owners" : name));
    return { record, version: body.read_version, fields };
  } catch {
    return null;
  }
}

/** Whether a write saved here came between the read a refused write rests on and that write, and changed the same thing: the same record, on
 * the same version or a later one, and a field in common (or both are acts on the whole of it). Only then is the refusal the person's own doing.
 * `whole`: the server refuses this write after any change to the record, so an earlier one to any field is what it was refused for. */
export function savedBefore(sent: string | null, whole = false): boolean {
  const mine = sent === null ? null : partsOf(sent);
  if (!mine) return false;
  return answeredWrites.entries.some((entry) => {
    const theirs = entry.sent ? partsOf(entry.sent) : null;
    if (!theirs || theirs.record !== mine.record || theirs.version < mine.version) return false;
    return whole || theirs.fields.some((name) => mine.fields.includes(name)) || (!theirs.fields.length && !mine.fields.length);
  });
}

function noteAnswered(header: string | null, position: string | null, sent: string | null, writer: Writer | null): (typeof answeredWrites.entries)[number] {
  answeredWrites.seq += 1;
  const at = position === null ? Number.NaN : Number(position);
  const entry = { seq: answeredWrites.seq, kinds: header === null ? null : header.split(",").filter(Boolean), position: Number.isFinite(at) ? at : null, sent, writer };
  answeredWrites.entries.push(entry);
  if (answeredWrites.entries.length > 200) answeredWrites.entries.splice(0, answeredWrites.entries.length - 200);
  return entry;
}

async function exchange<T>(method: "GET" | "POST" | "PUT" | "DELETE", path: string, init: RequestInit, signal: AbortSignal, writer: Writer | null): Promise<T> {
  const response = await fetch(`api/${path}`, { method, ...init, signal, headers: { ...authHeaders(), ...(init.headers as Record<string, string> | undefined) } });
  if (!response.ok) {
    let detail: string;
    try {
      const data = (await response.json()) as { detail?: unknown; error?: unknown };
      detail = typeof data.detail === "string" ? data.detail : typeof data.error === "string" ? data.error : "";
    } catch {
      detail = "";
    }
    const needs = response.headers.get("X-Cockpit-Needs");
    const sent = sentAs(method, path, init.body);
    throw new ApiError(response.status, wordsFor(response.status, detail), needs, response.headers.get("X-Cockpit-Field"), sent, needs === "look-again" && savedBefore(sent));
  }
  const noted = method === "GET" ? null : noteAnswered(response.headers.get("X-Changed-Kinds"), response.headers.get("X-Changed-Position"), sentAs(method, path, init.body), writer);
  // The server's own "done, nothing to say" has no body; any other answer that can't be read is a failure.
  const data = (response.status === 204 ? undefined : await response.json()) as T;
  // A refusal inside a normal answer saved nothing, so it never counts as the person's own earlier change.
  if (noted && (data as { refused?: unknown } | null)?.refused) noted.sent = null;
  return method === "GET" ? tagRead(data, response.headers.get("X-Events-Version")) : data;
}

const asJson = (body: unknown): RequestInit => (body === undefined ? { headers: {} } : { headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

async function call<T>(method: Method, path: string, body?: unknown): Promise<T> {
  return send<T>(method, path, asJson(body));
}

/** A call whose answer waits on something outside the app, or on a lot of work: a mailbox, an AI service, the web, a file read or a backup. It
 * has the long wait. Every call to a route the server marks `waits_outside` is made with this or `slowSend` (`tests/test_long_calls.py`). */
async function slow<T>(method: Method, path: string, body?: unknown): Promise<T> {
  return send<T>(method, path, asJson(body), true);
}

/** The same, for a call that sends a file's bytes. */
async function slowSend<T>(method: Method, path: string, init: RequestInit): Promise<T> {
  return send<T>(method, path, init, true);
}

/** A form's save of something the server refuses inside a normal answer (`refused`) when it changed since it was read. It fails like any other
 * refused save, so the form it came from stays open and says why. */
async function saveWhole<T extends { refused?: string | null }>(path: string, body: unknown): Promise<T> {
  const done = await call<T>("POST", path, body);
  if (!done.refused) return done;
  const sent = sentAs("POST", path, JSON.stringify(body));
  throw new ApiError(409, "", "look-again", null, sent, savedBefore(sent, true));
}

/** Details of a file being added; they go in the address, and the file's own bytes are the request body. */
export interface FileUpload {
  kind: string;
  project?: string | null;
  meta?: Record<string, unknown>;
  replaces?: string | null;
  /** The id of the person the file came from, such as the page it was added from. */
  fromPerson?: string | null;
}

const id = encodeURIComponent;
/** A namespaced name such as "plugin/name" keeps its slash; each part is encoded. */
const named = (name: string) => name.split("/").map(id).join("/");

export const api = {
  runtimeConfig: () => call<S["RuntimeConfig"]>("GET", "runtime-config"),
  notices: () => call<S["NoticesView"]>("GET", "notices"),
  status: () => call<S["Status"]>("GET", "status"),
  restart: () => call<S["RestartAsked"]>("POST", "restart"),
  /** What deleting the workspace would remove, each with its files and size, and what stays. */
  erasePlan: () => slow<S["ErasePlanView"]>("GET", "erase"),
  /** Deletes what the list with this token shows: the workspace, its history and its backups. The app stops after it. */
  erase: (body: S["EraseIn"]) => slow<S["EraseDone"]>("POST", "erase", body),
  removalCard: () => call<S["RemovalView"]>("GET", "desktop/removal"),
  removalOpenFolder: () => call<void>("POST", "desktop/removal/open-folder"),
  logFiles: () => call<S["LogFilesView"]>("GET", "desktop/logs"),
  logFilesOpen: () => call<void>("POST", "desktop/logs/open-folder"),
  removalShowApp: () => call<void>("POST", "desktop/removal/show-app"),
  changes: () => call<S["ChangeItem"][]>("GET", "changes"),
  /** One change with the details of what the assistant did, as they are read when the change is opened (the list holds each change's row). */
  anyChange: () => call<S["AnyChange"]>("GET", "changes/any"),
  changeAsking: (question: string) => call<S["ChangeItem"]>("GET", `changes/asking/${encodeURIComponent(question)}`),
  change: (request: string) => call<S["ChangeItem"]>("GET", `changes/${encodeURIComponent(request)}`),
  todayQueue: (side?: string) => call<S["QueueLineView"][]>("GET", side ? `today/queue?side=${encodeURIComponent(side)}` : "today/queue"),
  /** What waits for the working hours: how many lines, and when the first arrives. */
  todayHeld: () => call<S["HeldWork"]>("GET", "today/held"),
  showHeld: () => call<S["HeldWork"]>("POST", "today/held/show"),
  source: (src: string) => call<S["SourceView"]>("GET", `sources/${id(src)}`),
  widenSource: (src: string, body: S["SourceWiden"]) => call<S["Applied"]>("POST", `sources/${id(src)}/widen`, body),
  followups: () => call<S["FollowupSection"][]>("GET", "followups"),
  /** What a list left out the last time it was read, because one item in it can't be shown. */
  leftOut: (list: "followups" | "open-items" | "today/queue" | "brief") => call<S["NotShownView"][]>("GET", `left-out?list=${encodeURIComponent(list)}`),
  /** The outward acts (a message, a calendar entry, a file waiting to go out), newest first; the server keeps to the states asked for
   * and to at most `limit`. */
  acts: (want: { status?: readonly string[]; limit?: number } = {}) => {
    const q = new URLSearchParams();
    (want.status ?? []).forEach((s) => q.append("status", s));
    if (want.limit) q.set("limit", String(want.limit));
    const text = q.toString();
    return call<S["ActListView"]>("GET", text ? `acts?${text}` : "acts");
  },
  /** The connected calendar accounts a new event can be put on after the person's yes. */
  actCalendarOptions: () => call<S["ActCalendarOptionsView"]>("GET", "acts/calendar-options"),
  /** Say which AI accounts may read an area; the answer is who reads it now. */
  setAreaReader: (project: string, account: string, may_read: boolean) =>
    call<S["ProjectReading"]>("POST", `projects/${id(project)}/readers`, { account, may_read }),
  /** One change to the mail for several selected saved messages: an act for each, drafted in one change; nothing is carried out. */
  draftActBatch: (body: S["ActBatchIn"]) => call<S["ActBatchView"]>("POST", "acts/batch", body),
  /** The person's one yes on several acts: each is approved and sent in turn, and each says how it went. */
  sendActBatch: (body: S["ActBatchYesIn"]) => call<S["ActBatchResultView"]>("POST", "acts/batch/send", body),
  /** How far several acts given one yes, or taken back together, are: the server carries them out one after another. */
  actBatchProgress: (acts: string[]) => call<S["ActBatchResultView"]>("GET", `acts/batch/progress?${acts.map((a) => `act=${id(a)}`).join("&")}`),
  /** Take several sent acts back; each says whether it came back, or why not. */
  undoActBatch: (acts: string[]) => call<S["ActBatchResultView"]>("POST", "acts/batch/undo", { acts }),
  /** The one account the selected messages came in on and whether it lists its folders, for Move to. */
  actBatchOptions: (records: string[]) => call<S["ActBatchOptionsView"]>("GET", `acts/batch-options?${records.map((r) => `record=${id(r)}`).join("&")}`),
  /** The folders and labels an account's channel lists, for Move to and Label; `reason` says why a channel that can list gave none. */
  accountFolders: (account: string) => slow<S["AccountFoldersView"]>("GET", `acts/accounts/${id(account)}/folders`),
  /** One act, as its list line reads it. */
  readAct: (a: string) => call<S["ActView"]>("GET", `acts/${id(a)}`),
  /** The person drafts an act (a reply, a change to their mail, an answer to an invitation); nothing is sent. */
  draftAct: (body: S["ActDraftIn"]) => call<S["ActView"]>("POST", "acts", body),
  /** What can be done about a saved message, a calendar entry or a reply owed, and through which account. */
  actOptions: (record: string) => call<S["ActOptionsView"]>("GET", `acts/options?record=${id(record)}`),
  /** The free times to propose for a calendar entry's invitation. */
  freeSlots: (about: string) => call<S["FreeSlotsView"]>("GET", `acts/free-slots?about=${id(about)}`),
  /** The accounts an act can go through, with the switch for letting the assistant act after the person's yes. */
  actSendOptions: () => call<S["ActSendOptionsView"]>("GET", "acts/send-options"),
  /** The accounts a waiting message can be sent from after the person's yes. */
  accountsForAct: (a: string) => call<S["ActAccountsView"]>("GET", `acts/${id(a)}/accounts`),
  actAccounts: () => call<S["ActAccountsView"]>("GET", "acts/accounts"),
  /** Take a sent act back where its channel can; the result says whether it is undone, or why not. */
  takeBackAct: (a: string) => slow<S["ActResultView"]>("POST", `acts/${id(a)}/undo`),
  /** The person's yes on exactly what their screen showed: its fingerprint and the recipients called out they acknowledged. */
  approveAct: (a: string, body: S["ActApproveIn"]) => call<S["ActResultView"]>("POST", `acts/${id(a)}/approve`, body),
  /** Send an act that has the person's yes (the publisher checks again); the result says whether it went, failed or is unsure. */
  /** The folder picked for an Archive its mailbox had none for: kept for the mailbox, and the messages are filed there. */
  archiveActTo: (a: string, body: S["ActArchiveFolderIn"]) => slow<S["ActResultView"]>("POST", `acts/${id(a)}/archive-folder`, body),
  sendAct: (a: string, body: S["ActApproveIn"]) => slow<S["ActResultView"]>("POST", `acts/${id(a)}/send`, body),
  /** The person's tick on the information an act uses from other sides (or taking it back): the act comes back with the
   * fingerprint a yes would now cover. */
  /** The tick on one of a person's two messages, for exactly the questions it showed: refused when it holds others now, or one changed. */
  allowFollowupSides: (person: string, message: S["FollowupAllowSides"]["message"], questions: S["HeldItem"][], scope?: S["SectionScope"] | null) =>
    call<S["Applied"]>("POST", `followups/${id(person)}/allow-sides`, { allow: true, message, questions, ...(scope ? { scope } : {}) }),
  allowActSides: (a: string, allow = true, fingerprint?: string) =>
    call<S["ActView"]>("POST", `acts/${id(a)}/allow-sides`, { allow, ...(fingerprint ? { fingerprint } : {}) }),
  /** The person's own rewording of a draft's content; it clears any yes. */
  editAct: (a: string, body: S["ActEditIn"]) => call<S["ActView"]>("POST", `acts/${id(a)}/edit`, body),
  /** Content held for crediting the assistant: the name it holds is a person, so they join People. */
  nameIsAPerson: (a: string) => call<S["ActView"]>("POST", `acts/${id(a)}/name-is-a-person`),
  /** Take an act back; the result's change is what Undo takes. */
  withdrawAct: (a: string) => call<S["ActResultView"]>("POST", `acts/${id(a)}/withdraw`),
  /** The answer for an act the app can't confirm went out: `sent`, or `again` to send it again. */
  settleAct: (a: string, answer: S["ActSettleIn"]["answer"]) => slow<S["ActResultView"]>("POST", `acts/${id(a)}/settle`, { answer }),
  /** Whether the person has a business and what it is called, for the Personal / business filter. */
  business: () => call<S["BusinessState"]>("GET", "setup/business"),
  /** Answer the work question: Just me, or Me and my work (which adds a side). */
  chooseWork: (body: S["WorkIn"]) => call<S["BusinessState"]>("POST", "setup/work", body),
  /** Adds a side beside Personal (a job or a business); a name a side already has is that side. */
  addSide: (body: S["BusinessIn"]) => call<S["BusinessView"]>("POST", "setup/business", body),
  /** Chooses the hours a side keeps for what the assistant adds to Today on its own; the answer is a settings save, so Undo is the settings undo. */
  setSideHours: (side: string, body: S["SideHoursIn"]) => call<S["SettingsSaved"]>("POST", `sides/${id(side)}/hours`, body),
  /** Takes a side back out while setup is open and nothing is filed under it. */
  removeSide: (project: string) => call<S["BusinessState"]>("POST", `setup/sides/${id(project)}/remove`),
  /** Removes a side whenever the person asks: what is filed under it moves to Personal or ends with it, as one change with Undo. */
  removeSideWithWork: (project: string, where: S["SideRemoveIn"]["where"], organization: S["SideRemoveIn"]["organization"] = "keep") =>
    call<S["ProjectEndingDone"]>("POST", `sides/${id(project)}/remove`, { where, organization } satisfies S["SideRemoveIn"]),
  /** Undo of removeSide: the side comes back with its projects, as `kind` at `position` among the sides. */
  restoreSide: (project: string, body: S["SideRestoreIn"]) =>
    call<S["BusinessState"]>("POST", `setup/sides/${id(project)}/restore`, body),

  watchSources: () => call<S["WatchSourceView"][]>("GET", "watch"),
  /** Every source's account standing and nothing else, from one grouped read: what Today needs to tell which accounts are not being read. */
  accountHealth: () => call<S["AccountHealthSource"][]>("GET", "watch/account-health"),
  /** The go for a newly added source's intake: every item held for it starts. */
  intakeGo: (source: string) => call<S["IntakeStarted"]>("POST", `watch/${id(source)}/intake/go`),
  /** Use the copy a source serves now from now on, when it is older than the newest one it served (a recorded op, with Undo). */
  acceptCopy: (source: string) => call<S["Applied"]>("POST", `watch/${id(source)}/accept-copy`),
  /** "They were removed": the removals a folder read held back are handed in. */
  confirmRemovals: (source: string) => call<S["RemovalAnswer"]>("POST", `watch/${id(source)}/removals/confirm`),
  /** "Wait for them to come back": the hold stays and Today says no more about it. */
  pickSide: (request: string, side: string | null) => call<S["Applied"]>("POST", `requests/${id(request)}/pick-side`, { side }),
  createDraft: (action: string, seen: string) => call<S["Applied"]>("POST", `actions/${id(action)}/create-draft`, { seen }),
  declineDraft: (action: string) => call<S["Applied"]>("POST", `actions/${id(action)}/decline-draft`),
  personFactsSide: (person: string, side: string) => call<S["Applied"]>("POST", `people/${id(person)}/facts-side`, { side }),
  waitForFiles: (source: string) => call<S["RemovalAnswer"]>("POST", `watch/${id(source)}/removals/wait`),
  continueOlderRead: (source: string) => slow<S["LookBackView"]>("POST", `watch/${id(source)}/older-read/continue`),
  stopOlderRead: (source: string) => call<S["OlderReadStopped"]>("POST", `watch/${id(source)}/older-read/stop`),
  undoStopOlderRead: (source: string) => call<S["OlderReadStopped"]>("POST", `watch/${id(source)}/older-read/stop/undo`),
  /** What looking further back would take in and cost, before anything is read. */
  lookBackPreview: (source: string, days: number) =>
    slow<S["LookBackView"]>("GET", `watch/${id(source)}/look-back?days=${days}`),
  lookBack: (source: string, days: number) => slow<S["LookBackView"]>("POST", `watch/${id(source)}/look-back`, { days }),
  /** The reaches a first sign-in offers for reading mail in full, each with its count and cost; nothing is chosen. */
  fullRead: (source: string) => slow<S["FullReadView"]>("GET", `watch/${id(source)}/full-read`),
  /** The answer: a reach in days (read through the look further back, held for the go), or 0 for "not now". */
  answerFullRead: (source: string, days: number, fromNow = false) => slow<S["LookBackView"]>("POST", `watch/${id(source)}/full-read`, fromNow ? { days, from_now: true } : { days }),
  watchKinds: () => call<S["WatchKindView"][]>("GET", "watch/kinds"),
  mailServices: () => call<S["MailServiceView"][]>("GET", "watch/mail-services"),
  watchAuthors: () => call<S["WatchAuthorOption"][]>("GET", "watch/authors"),
  addSource: (body: S["WatchSourceIn"]) => slow<S["SettingsSaved"]>("POST", "watch/sources", body),
  changeSource: (src: string, body: S["WatchSourceChange"]) =>
    slow<S["SettingsSaved"]>("POST", `watch/sources/${id(src)}`, body),
  removeSource: (src: string, fingerprint: string, deleteSignIn?: boolean) =>
    call<S["SettingsSaved"]>("POST", `watch/sources/${id(src)}/remove`, {
      fingerprint,
      ...(deleteSignIn ? { delete_sign_in: true } : {}),
    } satisfies Partial<S["RemoveIn"]>),
  /** The folders of a mailbox source, and which one its server marks as sent mail. */
  watchFolders: (src: string) => slow<S["MailFoldersView"]>("GET", `watch/${id(src)}/folders`),
  addSentFolder: (src: string, body: S["SentFolderIn"]) => slow<S["SettingsSaved"]>("POST", `watch/${id(src)}/sent-folder`, body),
  /** Dismisses, for good, Today's line about the mailboxes that read no sent folder, all in one call. */
  dismissSentFolder: (sources: string[]) => call<S["Ok"]>("POST", "watch/sent-folder/dismiss", { sources } satisfies S["SentFolderDismissIn"]),
  dismissSentFolderUndo: (sources: string[]) => call<S["Ok"]>("POST", "watch/sent-folder/dismiss/undo", { sources } satisfies S["SentFolderDismissIn"]),
  /** The person's yes to renaming a folder made under the earlier name (`backups` or `workspace`). */
  renameFolder: (which: string, fingerprint: string) =>
    call<S["FolderRenamed"]>("POST", `folder-offers/${id(which)}/rename`, { fingerprint } satisfies S["FolderRenameIn"]),
  renameFolderUndo: () => call<S["Ok"]>("POST", "folder-offers/workspace/rename/undo"),
  /** Keeps the earlier name: the offer never comes back. */
  keepFolderName: (which: string) => call<S["Ok"]>("POST", `folder-offers/${id(which)}/keep`),
  keepFolderNameUndo: (which: string) => call<S["Ok"]>("POST", `folder-offers/${id(which)}/keep/undo`),
  /** The version running, and how the last look for a newer one ended and when. */
  updateLook: () => call<S["UpdateLook"]>("GET", "update/look"),
  /** Hides the offer of a newer version until an even newer one comes. */
  updateLater: (version: string) => call<S["Ok"]>("POST", `update/${id(version)}/later`),
  updateLaterUndo: (version: string) => call<S["Ok"]>("POST", `update/${id(version)}/later/undo`),
  /** Updates to the version and restarts: the app's window shows the steps and the app opens again by itself. */
  updateInstall: (version: string) => call<S["Ok"]>("POST", `update/${id(version)}/install`),
  /** The note that the app was updated has been seen: it leaves Today. */
  updateSeen: () => call<S["Ok"]>("POST", "update/updated/seen"),
  /** The highlights of the versions the person hasn't seen, and every version's for Help. */
  whatsNew: () => call<S["WhatsNewView"]>("GET", "whats-new"),
  /** They have been seen: the page doesn't open by itself again, and Today's line about the update goes. */
  whatsNewSeen: () => call<S["Ok"]>("POST", "whats-new/seen"),
  endedSeen: () => call<S["Ok"]>("POST", "report/ended/seen"),
  failingSeen: () => call<S["Ok"]>("POST", "report/failing/seen"),
  readSource: (src: string) => slow<S["WatchSourceView"]>("POST", `watch/${id(src)}/read`),
  checkReading: (src: string) => call<S["ReadingCheckView"]>("POST", `watch/${id(src)}/check-reading`),
  handInRecent: (src: string) => call<S["WatchSourceView"]>("POST", `watch/${id(src)}/recent`),
  autoClosed: () => call<S["AutoClosedView"][]>("GET", "auto-closed"),
  handledFiled: (side: string | null) => call<S["HandledFiledView"]>("GET", side ? `handled/filed?side=${id(side)}` : "handled/filed"),
  silentCloses: () => call<S["SilentClosesView"]>("GET", "silent-closes"),
  sinceYesterday: () => call<S["SinceYesterdayView"]>("GET", "since-yesterday"),
  sinceSeen: (until: string) => call<S["Ok"]>("POST", "since-yesterday/seen", { until } satisfies S["SinceSeen"]),
  closeSeen: (ref: string) => call<S["Created"]>("POST", "silent-closes/seen", { ref } satisfies S["SilentCloseSeen"]),
  closerLook: (req: string, readVersion: number) =>
    call<S["Created"]>("POST", `requests/${id(req)}/closer-look`, { read_version: readVersion }),
  /** What was handled for the person: one list (`tab`), grouped by `group` (the configured one when empty), narrowed by `q` and by the kind of `item`.
   * It answers with a page: `more` asks for more groups, or more rows of each, than the first page holds. */
  handled: (tab: S["HandledView"]["tab"], group: S["HandledView"]["group"] | null, q: string, item: S["HandledView"]["item"] = null, side: string | null = null, more: { groups?: number; rows?: number } = {}) => {
    const query = new URLSearchParams({ tab, q });
    if (group) query.set("group", group);
    if (item) query.set("item", item);
    if (side) query.set("side", side);
    if (more.groups) query.set("groups", String(more.groups));
    if (more.rows) query.set("rows", String(more.rows));
    return call<S["HandledView"]>("GET", `handled?${query.toString()}`);
  },
  /** How many each list on Handled for you holds, for a line that only counts. */
  /** What waits for the person on each screen that lists it, for the side menu and the side tabs. */
  waiting: () => call<S["WaitingCounts"]>("GET", "waiting"),
  /** The person opened a screen with a count of what is new in it. */
  looked: (screen: S["LookedAt"]["screen"]) => call<S["Ok"]>("POST", "waiting/looked", { screen } satisfies S["LookedAt"]),
  /** One mail item whole, from the copy kept on this computer. */
  handledMessage: (snapshot: string) => call<S["HandledMessage"]>("GET", `handled/${id(snapshot)}/message`),
  /** Work taken care of: the results under their day, newest first, narrowed by `q` and a side, with the items not read yet. */
  handledWorkList: (q: string, side: string | null = null) => {
    const query = new URLSearchParams({ q });
    if (side) query.set("side", side);
    return call<S["HandledWorkView"]>("GET", `handled/work?${query.toString()}`);
  },
  /** One result opened: reads only. */
  handledWorkDetail: (request: string) => call<S["HandledWorkDetail"]>("GET", `handled/work/${id(request)}`),
  /** Ask the assistant to reconsider a result: one rerun, named in the answer; asking again names the same one. */
  handledReconsider: (request: string) => call<S["HandledReconsidered"]>("POST", `handled/work/${id(request)}/reconsider`),
  /** Takes the rerun back while it has not started. */
  handledReconsiderUndo: (rerun: string) => call<S["Ok"]>("POST", `handled/work/${id(rerun)}/reconsider/undo`),
  /** How many things were done since the person last opened the list. */
  handledWorkNew: (side: string | null = null) => call<S["HandledWorkNew"]>("GET", side ? `handled/work/new?${new URLSearchParams({ side }).toString()}` : "handled/work/new"),
  handledCounts: (side: string | null = null) =>
    call<S["HandledCountsToday"]>("GET", side ? `handled/counts?${new URLSearchParams({ side }).toString()}` : "handled/counts"),
  closerLookUndo: (req: string) => call<S["Created"]>("POST", `requests/${id(req)}/closer-look/undo`),
  /** What can be said about a watched file (the saved copy `record` came from it): the files it can be linked to. */
  versions: (record: string) => call<S["VersionsView"]>("GET", `versions/${id(record)}`),
  /** Same document as another file of its folder. */
  versionSame: (record: string, other: string) =>
    call<S["VersionChosen"]>("POST", `versions/${id(record)}/same`, { other } satisfies S["VersionLinkIn"]),
  /** Not the same document; with the change a rule closed as an older version, that change is handed in after all. */
  versionApart: (record: string, closed?: { request: string; readVersion: number }) =>
    call<S["VersionChosen"]>("POST", `versions/${id(record)}/apart`, {
      request: closed?.request ?? null,
      read_version: closed?.readVersion ?? null,
    } satisfies S["VersionApartIn"]),
  /** The copy named is the current one of its family: the answer to the question about which is current. */
  versionAnswer: (question: string, file: string) =>
    call<S["VersionChosen"]>("POST", `versions/answer/${id(question)}`, { file } satisfies S["VersionAnswerIn"]),
  /** The person's answer about who wrote the documents a question names: they did, or somebody else. */
  documentAnswer: (question: string, who: "mine" | "theirs") => call<S["DocumentAnswered"]>("POST", `documents/answer/${id(question)}/${who}`),
  documentAnswerUndo: (question: string) => call<S["Ok"]>("POST", `documents/answer/${id(question)}/undo`),
  /** Those answers as kept; removing one asks about later files again. */
  knowledgeDocuments: () => call<S["DocumentAuthorView"][]>("GET", "knowledge/documents"),
  documentRemove: (record: string) => call<S["Ok"]>("POST", `knowledge/documents/${id(record)}/remove`),
  documentPutBack: (record: string) => call<S["Ok"]>("POST", `knowledge/documents/${id(record)}/put-back`),
  /** Undo a choice about versions, from what it answered with. */
  versionUndo: (made: S["VersionChosen"]) =>
    call<S["VersionChosen"]>("POST", "versions/undo", {
      changes: made.changes,
      request: made.request ?? null,
      asked: made.asked ?? null,
      signal: made.signal ?? null,
    } satisfies S["VersionUndoIn"]),
  handledWork: (item: string, readVersion: number, note?: string) =>
    call<S["HandledDone"]>("POST", `handled/${id(item)}/work`, { read_version: readVersion, ...(note ? { note } : {}) } satisfies S["BringInIn"]),
  /** Treat as one of the sides: handed in and filed under that side's project. */
  handledAs: (item: string, readVersion: number, side: string, note?: string) =>
    call<S["HandledDone"]>("POST", `handled/${id(item)}/work`, { read_version: readVersion, side, ...(note ? { note } : {}) } satisfies S["BringInIn"]),
  /** Treat as, from the list of mail that came in: mail the assistant already handled with a result has that undone first. */
  handledTreatAs: (item: string, readVersion: number, side: string) =>
    call<S["HandledDone"]>("POST", `handled/${id(item)}/treat-as`, { read_version: readVersion, side } satisfies S["TreatAsIn"]),
  handledPersonal: (item: string, readVersion: number) =>
    call<S["HandledDone"]>("POST", `handled/${id(item)}/personal`, { read_version: readVersion }),
  handledUndo: (item: string, readVersion: number) =>
    call<S["HandledDone"]>("POST", `handled/${id(item)}/undo`, { read_version: readVersion }),
  /** `restore` is the mark a Bring it in took the message out with: Undo passes it so the message goes back as it was. */
  setAsideMail: (item: string, section: S["SetAsideIn"]["section"], restore?: S["SetAsideMark"] | null) =>
    call<S["SetAsideDone"]>("POST", `mail/${id(item)}/set-aside`, { section, ...(restore ? { restore } : {}) } satisfies S["SetAsideIn"]),
  isWork: (item: string, readVersion: number) =>
    call<S["SetAsideDone"]>("POST", `set-aside/${id(item)}/work`, { read_version: readVersion }),
  putBack: (item: string, readVersion: number) =>
    call<S["SetAsideDone"]>("POST", `set-aside/${id(item)}/put-back`, { read_version: readVersion }),
  sortingRule: (body: S["SortingRuleIn"]) => call<S["SettingsSaved"]>("POST", "watch/sorting", body),

  /** Ask the assistant; with a side, the answer draws only on that side's items (the side the person picked on screen). */
  ask: (question: string, side?: string | null, again?: { ask: string; picked: S["PointedPick"][] }, more?: { thread?: string; openedFrom?: S["RecordRef"] | null }) =>
    call<S["Created"]>("POST", "ask", {
      question,
      ...(side ? { side } : {}),
      ...(again ? { again: again.ask, picked: again.picked } : {}),
      ...(more?.thread ? { thread: more.thread } : {}),
      ...(more?.openedFrom ? { opened_from: more.openedFrom } : {}),
    }),
  /** Continue in a conversation: the answered ask becomes the first turn of a conversation on the record it was opened from, or a
   * thread kept in Ask. Starts no AI work. */
  continueAsk: (ask: string) => call<S["ContinuedView"]>("POST", `asks/${id(ask)}/continue`),
  /** What is shown before something is sent: the side, the account, where its data goes and the price state. Calls no AI. */
  disclosure: (kind: S["DisclosureView"]["kind"], over: { task?: string | null; side?: string | null; record?: S["RecordRef"] | null; project?: string | null; level?: string | null; words?: string } = {}) => {
    const q = new URLSearchParams({ kind });
    if (over.task) q.set("task", over.task);
    if (over.side) q.set("side", over.side);
    if (over.record) {
      q.set("record_kind", over.record.kind);
      q.set("record_id", over.record.id);
    }
    if (over.project) q.set("project", over.project);
    if (over.level) q.set("level", over.level);
    if (over.words?.trim()) q.set("words", over.words);
    return call<S["DisclosureView"]>("GET", `disclosure?${q.toString()}`);
  },
  /** Local search: people, projects and open to-dos matching the words; free, no AI call. */
  /** The user guide shipped with the app, every section in order: free, offline, no AI call. */
  guide: () => call<S["GuideView"]>("GET", "guide"),
  search: (q: string, all: string[] = []) => call<S["SearchResults"]>("GET", `search?q=${encodeURIComponent(q)}${all.length ? `&all=${all.join(",")}` : ""}`),
  asks: () => call<S["AskView"][]>("GET", "asks"),
  /** The conversation kept on a record, and saying something in it. */
  conversation: (kind: string, record: string) => call<S["ConversationView"]>("GET", `records/${id(kind)}/${id(record)}/conversation`),
  say: (kind: string, record: string, message: string, more: Partial<Omit<S["ConversationIn"], "message">> = {}) =>
    call<S["Created"]>("POST", `records/${id(kind)}/${id(record)}/conversation`, { message, ...more }),
  /** Save one file or picture sent with a message, on the conversation's side; nothing is queued or sent to an account here. */
  attachToConversation: (kind: string, record: string, file: Blob & { name: string }) =>
    slowSend<S["AttachedView"]>("POST", `records/${id(kind)}/${id(record)}/conversation/attach?${new URLSearchParams({ name: file.name }).toString()}`, {
      headers: { "content-type": file.type || "application/octet-stream" },
      body: file,
    }),
  /** The saved inputs a conversation drew on, each with where it came from and its side. */
  conversationSources: (kind: string, record: string) => call<S["ConversationSourcesView"]>("GET", `records/${id(kind)}/${id(record)}/conversation/sources`),
  /** The step before private discussion becomes work on a side: the instruction, what may go, what stays out. Makes nothing. */
  workStep: (kind: string, record: string, side: string) =>
    call<S["ScopedStepView"]>("GET", `records/${id(kind)}/${id(record)}/conversation/work?${new URLSearchParams({ side }).toString()}`),
  /** Make the work on one side from the confirmed instruction and the ticked originals; the server checks each again. */
  makeWork: (kind: string, record: string, body: S["ScopedWorkIn"]) =>
    call<S["ScopedWorkMade"]>("POST", `records/${id(kind)}/${id(record)}/conversation/work`, body),
  quality: () => call<S["QualityView"]>("GET", "quality"),
  /** How long a screen that looks over the assistant's work was open and in view on one visit. */
  reviewTime: (body: S["ReviewTimeIn"]) => call<S["ReviewTimeSaved"]>("POST", "quality/review-time", body),
  /** An error in the screens, for the app's log: its kind and its place in the code (`lib/screen-errors.ts`). */
  screenError: (error: S["ScreenErrorIn"]) => call<S["Ok"]>("POST", "screen-errors", error),
  /** The last failures Send feedback may add to a message, already masked by the server. */
  feedbackProblems: () => call<S["FeedbackProblems"]>("GET", "feedback/problems"),
  alphaMeasures: () => call<S["AlphaNumbers"]>("GET", "alpha-measures"),
  /** What goes to the makers besides the person's words; the log lines and the rest only a problem carries are read for a problem only. */
  reportFacts: (kind: S["ReportSend"]["kind"]) => call<S["ReportFacts"]>("GET", kind === "problem" ? "report/facts" : `report/facts?kind=${kind}`),
  /** What a report would hold if it were sent, part by part, for the person to copy. */
  copyReport: (body: S["ReportCopyIn"]) => call<S["ReportParts"]>("POST", "report/copy", body),
  sendReport: (body: S["ReportSend"]) => slow<S["ReportSent"]>("POST", "report/send", body),
  /** Save, or correct, the person's own count for a day: what Undo takes comes back as `previous`. */
  saveCount: (day: string, body: S["QualityCountIn"]) => call<S["QualityCountSaved"]>("PUT", `quality/counts/${id(day)}`, body),
  undoCount: (day: string, previous: S["QualityCountBefore"] | null) =>
    call<S["Ok"]>("POST", `quality/counts/${id(day)}/undo`, { previous } satisfies S["QualityCountUndo"]),
  /** Draw the sample of messages to read on one's own (refused without consent, or when one was already drawn). */
  drawSample: () => call<S["QualitySample"]>("POST", "quality/sample"),
  /** Save, or correct, what the person found in one message of the sample: what Undo takes comes back as `previous`. */
  readSampleMessage: (sample: string, source: string, body: S["QualitySampleReadIn"]) =>
    call<S["QualitySampleReadSaved"]>("PUT", `quality/sample/${id(sample)}/items/${id(source)}`, body),
  undoSampleMessage: (sample: string, source: string, previous: S["QualityCountBefore"] | null) =>
    call<S["Ok"]>("POST", `quality/sample/${id(sample)}/items/${id(source)}/undo`, { previous } satisfies S["QualityCountUndo"]),
  missed: (said: Said) => call<S["MissedSent"]>("POST", "missed", { text: said.typed, ...pastedIn(said) }),
  applyProposal: (proposal: string, body: S["ProposalApply"]) =>
    call<S["SettingsSaved"]>("POST", `setting-proposals/${id(proposal)}/apply`, body),
  dismissProposal: (proposal: string, readVersion: number) =>
    call<S["Created"]>("POST", `setting-proposals/${id(proposal)}/dismiss`, { read_version: readVersion }),
  reportSent: (report: string, readVersion: number) =>
    call<S["Created"]>("POST", `reports/${id(report)}/sent`, { read_version: readVersion }),
  dismissReport: (report: string, readVersion: number) =>
    call<S["Created"]>("POST", `reports/${id(report)}/dismiss`, { read_version: readVersion }),
  readAnswer: (request: string) => call<S["Created"]>("POST", `asks/${id(request)}/read`, {}),
  correctAnswer: (request: string, note: string) =>
    call<S["Created"]>("POST", `asks/${id(request)}/correction`, { note }),
  answerVerdict: (request: string, helpful: boolean) =>
    call<S["Created"]>("POST", `asks/${id(request)}/verdict`, { helpful }),
  undoAnswerVerdict: (signal: string) => call<S["Ok"]>("POST", `asks/verdict/${id(signal)}/undo`, {}),
  people: () => call<S["PersonView"][]>("GET", "people"),

  stageRecords: () => call<S["StageView"][]>("GET", "stages/records"),
  stageReady: () => call<S["StageView"][]>("GET", "stages/ready"),
  stageRequests: () => call<S["StageRequestView"][]>("GET", "stages/requests"),
  stageHistory: (kind: string, record: string) =>
    call<S["StageHistoryEntry"][]>("GET", `records/${id(record)}/stage-history?kind=${id(kind)}`),
  stageMove: (body: S["StageMove"]) => call<S["StageMoved"]>("POST", "stages/move", body),
  stageGo: (request: string, readVersion: number) =>
    call<S["Ok"]>("POST", `requests/${id(request)}/go`, { read_version: readVersion }),

  /** Everything one press of Hand in sends, in one request: a line of JSON (what the person typed, what they brought in, and each file's
   * name and size), then the files' bytes. It is saved whole or refused whole, and the same `key` twice is handed in once. */
  handInSheet: (sheet: HandInSheet, files: File[]) => {
    const head = { ...sheet, files: files.map((f) => ({ name: f.name, media_type: f.type, size: f.size })) };
    return slowSend<S["HandedSheet"]>("POST", "handin/sheet", {
      headers: { "content-type": "application/octet-stream" },
      body: new Blob([`${JSON.stringify(head)}\n`, ...files]),
    });
  },
  handInsWaiting: () => call<S["HandInWaitingView"][]>("GET", "handin/waiting"),
  /** Keep an area the assistant offered, under the name the person chose: start it and file its items under it. */
  keepArea: (offer: string, name?: string, side?: string) => call<S["AreaKept"]>("POST", "areas/keep", { offer, name: name || null, ...(side ? { side } : {}) }),
  /** Turn an offered area down for good: the offer is marked dismissed and is not made again, with one change to undo. */
  dismissArea: (offer: string) => call<S["AreaDismissed"]>("POST", "areas/dismiss", { offer }),
  /** Lets go of a batch in which something couldn't be recorded: what was done stays. Undo is `bringBackBatch`. */
  dismissBatch: (changesets: string[], onlyRead = false) => call<S["BatchDismissed"]>("POST", "changesets/dismiss", { changesets, ...(onlyRead ? { only_read: true } : {}) } satisfies S["BatchDismissIn"]),
  bringBackBatch: (done: S["BatchDismissed"]) => call<S["BatchBroughtBack"]>("POST", "changesets/bring-back", done),
  /** Move the person's own calendar entry; Undo is the changeset it returns. */
  moveEvent: (event: string, body: S["EventMoveIn"]) => saveWhole<S["EventChanged"]>(`events/${id(event)}/move`, body),
  /** Cancel the person's own calendar entry; Undo brings it back. */
  cancelEvent: (event: string, body: S["EventCancelIn"]) => call<S["EventChanged"]>("POST", `events/${id(event)}/cancel`, body),
  /** Change the place, the repeat or the role of the person's own entry; Undo is the changeset it returns. */
  editEvent: (event: string, body: S["EventEditIn"]) => saveWhole<S["EventChanged"]>(`events/${id(event)}/edit`, body),
  /** Call off the person's own entry: it is held, with the to-dos tied to it, and Undo puts both back. */
  callOffEvent: (event: string) => call<S["EventChanged"]>("POST", `events/${id(event)}/call-off`),
  /** Give a called-off entry a new time; its to-dos come off hold with the new day, in one change. */
  newDateEvent: (event: string, body: S["EventNewDateIn"]) => call<S["EventChanged"]>("POST", `events/${id(event)}/new-date`, body),
  /** Drop a called-off entry with the person's reason. */
  dropEvent: (event: string, reason: string) => call<S["EventChanged"]>("POST", `events/${id(event)}/drop`, { reason }),
  /** Keep the to-dos held for a dropped entry, or drop them with its reason. */
  keepEventTodos: (event: string) => call<S["EventChanged"]>("POST", `events/${id(event)}/keep-todos`),
  dropEventTodos: (event: string) => call<S["EventChanged"]>("POST", `events/${id(event)}/drop-todos`),
  undo: (cs: string, ops?: number[]) => call<S["UndoReport"]>("POST", `changesets/${id(cs)}/undo`, { ops: ops ?? null }),
  /** `ops` names the items the note is about: only they are undone and sent back. */
  sendBack: (cs: string, note: string, undoFirst = true, ops?: number[], brought?: true) =>
    call<S["Requeued"]>("POST", `changesets/${id(cs)}/send-back`, { note, ...(undoFirst ? {} : { undo_first: false }), ...(ops ? { ops } : {}), ...(brought ? { brought } : {}) }),
  /** Keep a group of an answer the task kind grouped (its held ops are applied), drop it (its applied ops are undone and its
   * held ones kept as they were), or release every held op of the answer together. */
  keepGroup: (cs: string, group: number) => call<S["AnswerGroupDone"]>("POST", `changesets/${id(cs)}/groups/${group}/keep`),
  dropGroup: (cs: string, group: number) => call<S["AnswerGroupDone"]>("POST", `changesets/${id(cs)}/groups/${group}/drop`),
  releaseAll: (cs: string) => call<S["AnswerGroupDone"]>("POST", `changesets/${id(cs)}/release-all`),
  /** Yes to a held step. `text`, for a rule the person rewrote before saving it, is the rule as they want it. */
  release: (cs: string, index: number, person?: string, organization?: string, text?: string, side?: string) =>
    call<S["Ok"]>("POST", `changesets/${id(cs)}/ops/${index}/release`, { person: person ?? null, ...(organization ? { organization } : {}), ...(text ? { text } : {}), ...(side ? { side } : {}) }),
  /** "Drop it and draft the note": applies the held drop and drafts a note to each person who was told, for the person's yes. */
  releaseWithNote: (cs: string, index: number) => call<S["DropNoteDone"]>("POST", `changesets/${id(cs)}/ops/${index}/release-with-note`),
  newPersonForm: (q: string) => call<S["NewPersonPrefillView"]>("GET", `questions/${id(q)}/new-person`),
  addNewPerson: (q: string, body: S["NewPersonIn"]) => call<S["NewPersonDone"]>("POST", `questions/${id(q)}/new-person`, body),
  projectPartOf: (cs: string, index: number, project: string) =>
    call<S["Applied"]>("POST", `changesets/${id(cs)}/ops/${index}/part-of`, { project }),
  notAProject: (cs: string, index: number) => call<S["Applied"]>("POST", `changesets/${id(cs)}/ops/${index}/not-a-project`),
  answer: (q: string, body: Partial<S["Answer"]>) => call<S["Noted"]>("POST", `questions/${id(q)}/answer`, body),
  /** Take back who a name is, or that it is a business: in every message the answer settled, each asked about again. An answer that had
   * its message read again is taken back too, with what came of it. */
  answerUndo: (q: string) => call<S["Ok"]>("POST", `questions/${id(q)}/answer/undo`),
  /** A note goes with the change only when there is one: with none, the request is the same as it always was. */
  actionStatus: (a: string, status: S["ActionState"]["status"], note?: Said) =>
    call<S["Noted"]>("POST", `actions/${id(a)}/status`, { status, ...noteBody(note) }),
  /** Undo Reopen: the to-do is done again as it was, by whom and on which words. */
  reopenUndo: (a: string) => call<S["Ok"]>("POST", `actions/${id(a)}/reopen/undo`),
  /** Take back a guess from what was learned: the to-do gets the owners it would have had. */
  takeBackGuess: (a: string) => call<S["Applied"]>("POST", `actions/${id(a)}/take-back-guess`),
  /** Ask the assistant to draft the work an open action stands for; the action stays the person's. */
  handOver: (a: string, note?: string) => call<S["HandedOver"]>("POST", `actions/${id(a)}/hand-over`, note ? { note } : {}),
  /** Add a meeting in one line, or merge it into the one already on the calendar. */
  addMeeting: (body: S["MeetingIn"]) => call<S["MeetingAdded"]>("POST", "calendar/meetings", body),
  /** The actions the assistant has in hand, and which of them has a draft waiting for review. */
  handed: () => call<S["HandedActionView"][]>("GET", "actions/handed"),
  /** Put an action on hold, waiting for words, or blocked on the person, action or question `on` names. */
  putOnHold: (a: string, waiting_for: string, on?: string | null, until?: string | null) =>
    call<S["HoldChanged"]>("POST", `actions/${id(a)}/hold`, { waiting_for, ...(on ? { on } : {}), ...(until ? { until } : {}) }),
  /** Hold an unsent question for a meeting, a series or a day; null sends it now. */
  holdQuestion: (q: string, held_for: S["HeldForIn"] | null) =>
    call<S["HeldChanged"]>("POST", `questions/${id(q)}/held-for`, { held_for }),
  /** Hold a person's whole message (every question ready to send) for a meeting, a series or a day; with `scope`, the message
   * for that side alone. */
  holdMessage: (person: string, held_for: S["HeldForIn"], scope?: S["SectionScope"] | null) =>
    call<S["HeldMessageChanged"]>("POST", `followups/${id(person)}/held-for`, { held_for, ...(scope ? { scope } : {}) }),
  restoreMessageHolds: (person: string, holds: S["QuestionHold"][]) =>
    call<S["Ok"]>("POST", `followups/${id(person)}/held-for/restore`, { holds }),
  takeOffHold: (a: string) => call<S["HoldChanged"]>("POST", `actions/${id(a)}/unhold`),
  restoreHold: (a: string, hold: S["HoldState"] | null) => call<S["Ok"]>("POST", `actions/${id(a)}/hold/restore`, { hold }),
  reply: (q: string, text: string) => call<S["Handed"]>("POST", `questions/${id(q)}/reply`, { text }),
  retry: (req: string, use?: string) =>
    call<S["Ok"]>("POST", `requests/${id(req)}/retry`, use ? { use } : undefined),
  allowData: (req: string) => call<S["DataLevelAllowed"]>("POST", `requests/${id(req)}/allow-data`),
  requestAccounts: (req: string) => call<S["AccountChoice"][]>("GET", `requests/${id(req)}/accounts`),
  dismiss: (req: string, readVersion: number) =>
    call<S["RequestChanged"]>("POST", `requests/${id(req)}/dismiss`, { read_version: readVersion }),
  undismiss: (req: string, readVersion: number) =>
    call<S["RequestChanged"]>("POST", `requests/${id(req)}/undismiss`, { read_version: readVersion }),
  markSent: (person: string, text: string | null, held?: S["HeldItems"] | null, reconciled?: boolean, scope?: S["SectionScope"] | null) =>
    call<S["SentCounts"]>("POST", `followups/${id(person)}/mark-sent`, {
      text,
      held: held ?? null,
      ...(reconciled ? { reconciled: true } : {}),
      ...(scope ? { scope } : {}),
    }),
  unmarkSent: (person: string, body: S["Unmark"]) =>
    call<S["Ok"]>("POST", `followups/${id(person)}/unmark-sent`, body),
  nudgeSent: (person: string, body: S["NudgeSent"]) =>
    call<S["NudgeRecorded"]>("POST", `followups/${id(person)}/followed-up`, body),
  nudgeUnsent: (person: string, body: S["NudgeUnsent"]) =>
    call<S["Ok"]>("POST", `followups/${id(person)}/unfollow`, body),
  followedUp: (person: string, action: string, note?: Said) =>
    call<S["FollowedUp"]>("POST", `followups/${id(person)}/actions/${id(action)}/followed-up`, noteBody(note)),
  unfollow: (person: string, action: string, body: S["Unfollow"]) =>
    call<S["Ok"]>("POST", `followups/${id(person)}/actions/${id(action)}/unfollow`, body),
  theyFinished: (person: string, action: string, note?: Said) =>
    call<S["Noted"]>("POST", `followups/${id(person)}/actions/${id(action)}/finished`, noteBody(note)),
  backup: () => slow<S["Status"]>("POST", "backup"),
  /** Says whether a workspace opened at a new place was moved or copied; nothing is copied from it until said. */
  backupPlace: (answer: "moved" | "copy") => call<S["Ok"]>("POST", `backup/place/${answer}`),
  /** Takes that answer back until the next copy is made. */
  backupPlaceUndo: () => call<S["Ok"]>("POST", "backup/place-undo"),
  backups: () => call<S["BackupsView"]>("GET", "backups"),
  /** Makes ready the restore of one copy (an encrypted one with its key); nothing is replaced until the next start. */
  restoreCopy: (body: S["RestoreCopyIn"]) => slow<S["RestoreStaged"]>("POST", "backups/restore", body),
  /** Cancels the restore that waits for the next start. */
  cancelRestore: () => slow<S["Ok"]>("POST", "backups/restore/cancel"),
  /** Makes ready the return to what was there before the last restore. */
  putBackRestore: () => slow<S["RestoreStaged"]>("POST", "restore/put-back"),
  /** Takes the line about the last restore off Today. */
  dismissRestore: () => slow<S["Ok"]>("POST", "restore/dismiss"),

  /** What the assistant learned from each correction that has something to show, for the line under its card. */
  learned: () => call<S["LearnedView"]>("GET", "knowledge/learned"),
  /** The people the assistant offers to add. */
  peopleOffers: () => call<S["PeopleOffersView"]>("GET", "knowledge/people"),
  /** The go for the learning runs held for the catch-up list: they all start. */
  catchUpGo: () => call<S["CatchUpStarted"]>("POST", "knowledge/catch-up/go"),
  /** Keeps someone the assistant offered: they are added to People, with the offer settled, in one change. */
  keepPerson: (offer: string) => call<S["Applied"]>("POST", `knowledge/people/${id(offer)}/keep`),
  /** "Not this one" on an offered person: left out for good; the answer is the change that Undo takes back. */
  leavePersonOut: (offer: string) => call<S["Applied"]>("POST", `knowledge/people/${id(offer)}/not-this-one`),
  /** How many open to-dos still carry a guess the entry made. */
  knowledgeGuesses: (entry: string) => call<S["KnowledgeGuesses"]>("GET", `knowledge/${id(entry)}/guesses`),
  /** Takes back every guess the entry made, in one change that Undo takes back. */
  takeBackGuesses: (entry: string) => call<S["Applied"]>("POST", `knowledge/${id(entry)}/take-back-guesses`),
  /** A word of the person's own with what it means, kept as an active glossary entry. */
  addTerm: (term: string, meaning: string) => call<S["Applied"]>("POST", "knowledge/terms", { term, meaning }),
  narrowKnowledge: (entry: string, body: S["KnowledgeNarrow"]) =>
    call<S["Applied"]>("POST", `knowledge/${id(entry)}/narrow`, body),
  /** What the assistant learned on its own today, each with what it means and where it was seen. */
  learnedToday: () => call<S["LearnedTodayView"]>("GET", "knowledge/learned-today"),
  /** "That's wrong" on something in use: it stops at once, is set aside with that reason, and a correction is recorded. */
  wrongKnowledge: (entry: string, readVersion: number) =>
    call<S["Applied"]>("POST", `knowledge/${id(entry)}/wrong`, { read_version: readVersion }),
  /** What is right instead of something taken out with "That's wrong", in the person's words. Words that would give power come back with why, and are used once sent again as `confirmed`. */
  rightKnowledge: (entry: string, words: string, confirmed = false) =>
    call<S["KnowledgeRightAnswer"]>("POST", `knowledge/${id(entry)}/right`, { words, confirmed }),
  retireKnowledge: (entry: string, readVersion: number) =>
    call<S["Applied"]>("POST", `knowledge/${id(entry)}/retire`, { read_version: readVersion }),
  /** Brings a retired or set-aside entry back into use, as the person's own Keep. */
  reuseKnowledge: (entry: string, readVersion: number) =>
    call<S["Applied"]>("POST", `knowledge/${id(entry)}/reuse`, { read_version: readVersion }),
  /** Correcting something the assistant made; a note, typed or pasted, is required. `brought` says the note holds words the person
   * pasted and sends as theirs. */
  changeThis: (kind: string, item: string, note: Said, brought = false) =>
    call<S["ChangeRequested"]>("POST", `items/${id(kind)}/${id(item)}/change`, brought ? { ...noteBody(note), brought } : noteBody(note)),
  rewordQuestion: (q: string, body: S["QuestionRewordIn"]) => call<S["Applied"]>("POST", `questions/${id(q)}/reword`, body),
  rerouteQuestion: (q: string, to: string) => call<S["Applied"]>("POST", `questions/${id(q)}/reroute`, { to }),
  /** Every open to-do and every open question, each with what its row shows. */
  openItems: () => call<S["OpenItemsView"]>("GET", "open-items"),
  doneItems: () => call<S["DoneItemsView"]>("GET", "open-items/done"),
  /** Keep this to-do and close the one it nearly repeats; `read_version` and `other_version` are the versions as read. */
  mergeActions: (keep: string, body: S["ActionMergeIn"]) => call<S["Applied"]>("POST", `actions/${id(keep)}/merge`, body),
  /** Drop an action that is no longer needed, with Undo. */
  dropAction: (a: string, reason: string) => call<S["DropDone"]>("POST", `actions/${id(a)}/drop`, { reason }),
  /** The reply a to-do owes with its draft, for its own page; no line when it owes none. */
  replyOwed: (a: string) => call<S["ReplyOwedView"]>("GET", `actions/${id(a)}/reply`),
  reviewReply: (a: string, body: S["ActionReplyIn"]) => call<S["Applied"]>("POST", `actions/${id(a)}/reply`, body),
  answeredAnotherWay: (a: string, body: S["AnsweredAnotherWayIn"]) => call<S["Applied"]>("POST", `replies/${id(a)}/answered`, body),
  /** Keep the drafted reply as the person copied it, so the message they send can be matched to it. */
  replyCopied: (a: string) => call<S["Copied"]>("POST", `replies/${id(a)}/copied`),
  /** Keep the draft made for an action as the person copied it; the action stays open until the sent message is seen. */
  workCopied: (a: string) => call<S["Copied"]>("POST", `actions/${id(a)}/work/copied`),
  /** The answer to "Did your message go out?"; the result is what Undo takes. */
  settleCopy: (c: string, how: S["CopyAnswer"]["how"]) => call<S["CopySettled"]>("POST", `copies/${id(c)}/settle`, { how }),
  unsettleCopy: (c: string, body: S["CopySettled"]) => call<S["Ok"]>("POST", `copies/${id(c)}/unsettle`, body),
  /** Add an action waiting for an owner to the open action it nearly repeats; `readVersion` is that action's version as read. */
  foldAction: (cs: string, index: number, into: string, readVersion: number) =>
    call<S["Applied"]>("POST", `changesets/${id(cs)}/ops/${index}/fold`, { into, read_version: readVersion }),
  dropQuestion: (q: string, reason: string) => call<S["Applied"]>("POST", `questions/${id(q)}/drop`, { reason }),
  droppedQuestions: () => call<S["DroppedQuestionView"][]>("GET", "questions/dropped"),
  askQuestionAgain: (q: string) => call<S["Applied"]>("POST", `questions/${id(q)}/ask-again`, {}),
  questionSent: (q: string) => call<S["Applied"]>("POST", `questions/${id(q)}/sent`, {}),
  projects: () => call<S["ProjectView"][]>("GET", "projects"),
  notes: () => call<S["NoteView"][]>("GET", "notes"),
  unfiled: () => call<S["UnfiledView"]>("GET", "unfiled"),
  fileUnfiled: (body: S["UnfiledFile"]) => call<S["Applied"]>("POST", "unfiled/file", body),
  /** Who the things made with their place left open are from, one question for each sender, and the sides to answer with. */
  whose: () => call<S["WhoseQuestions"]>("GET", "whose"),
  /** Answers one of those questions: kept on the person (or the sender), and what waited for it is filed, with one Undo. */
  whoseAnswer: (body: S["WhoseAnswer"]) => call<S["WhoseAnswered"]>("POST", "whose/answer", body),
  /** "That's wrong" on something filed from such an answer: the answer is taken back and asked again. */
  whoseWrong: (body: S["WhoseWrong"]) => call<S["Applied"]>("POST", "whose/wrong", body),
  /** The grouped questions of which side unsure items belong to: one for each side, at most once a day. */
  filingQuestions: () => call<S["FilingQuestions"]>("GET", "filing/questions"),
  /** Moves unsure items from Personal to a side as the person's own change, with Undo. */
  filingMove: (body: S["FilingMove"]) => call<S["FilingMoved"]>("POST", "filing/move", body),
  filingWrongSide: (body: S["FilingWrongSide"]) => call<S["FilingWronged"]>("POST", "filing/wrong-side", body),
  /** Keeps unsure items under Personal: they are not asked about again. */
  filingKeep: (body: S["FilingMove"]) => call<S["FilingKept"]>("POST", "filing/keep", body),
  projectKnows: (project: string) => call<S["ProjectKnowsView"]>("GET", `projects/${id(project)}/knows`),
  seriesPage: (series: string) => call<S["SeriesPageView"]>("GET", `series/${id(series)}/page`),
  recordPage: (kind: string, record: string) => call<S["RecordPageView"]>("GET", `record-pages/${id(record)}?kind=${id(kind)}`),
  /** The answer to "Done by <owner>, or no longer needed?": done credits the owners, called off credits nobody. */
  endingAnswer: (cs: string, index: number, ending: "done" | "called_off") => call<S["DropDone"]>("POST", `changesets/${id(cs)}/ops/${index}/ending`, { ending }),
  /** The one answer to the endings a message asks for: the steps to close, and those that stay open. */
  answerEndings: (cs: string, body: S["EndingsAnswer"]) => call<S["EndingsDone"]>("POST", `changesets/${id(cs)}/endings`, body),
  /** A project ending that waits for the person: the open items it would drop, and what add-ons leave open. */
  projectEnding: (cs: string, index: number) => call<S["ProjectEndingView"]>("GET", `changesets/${id(cs)}/ops/${index}/project-ending`),
  /** End the project and drop the items not in `keep`, or (`end` false) keep the project and every item as they are. */
  chooseProjectEnding: (cs: string, index: number, body: S["ProjectEndingChoice"]) => call<S["ProjectEndingDone"]>("POST", `changesets/${id(cs)}/ops/${index}/project-ending`, body),
  declineOp: (cs: string, index: number, note?: Said) =>
    call<S["Noted"]>("POST", `changesets/${id(cs)}/ops/${index}/decline`, noteBody(note)),
  /** Take back a yes to a held question: it is undone and the question waits for the person again. */
  /** Which rule wins when a rule the person stated contradicts one in force: the new one (the old is retired in a change of
   * its own, returned as `retired`), the existing one, or both (with the new rule's target narrowed when `applies_to` is given). */
  ruleAnswer: (cs: string, index: number, choice: "new" | "existing" | "both", applies_to?: S["Scope"]) =>
    call<S["RuleAnswered"]>("POST", `changesets/${id(cs)}/ops/${index}/rule-answer`, { choice, applies_to: applies_to ?? null }),
  unreleaseOp: (cs: string, index: number) => call<S["UndoReport"]>("POST", `changesets/${id(cs)}/ops/${index}/unrelease`),
  undeclineOp: (cs: string, index: number) => call<S["Ok"]>("POST", `changesets/${id(cs)}/ops/${index}/undecline`),
  addPerson: (body: S["PersonIn"]) => call<S["Created"]>("POST", "people", body),
  /** Someone being added turned out to be on file: what was typed goes on their entry, with Undo when it added anything. */
  addPersonDetails: (person: string, body: S["PersonIn"]) => call<S["PersonDetailsAdded"]>("POST", `people/${id(person)}/add-details`, body),
  /** Whether two entries, or a sender and an entry, are one person: the questions that stand, and the answer to one. */
  samePerson: () => call<S["SamePersonAsks"]>("GET", "same-person"),
  samePersonAnswer: (body: S["SamePersonAnswer"]) => call<S["SamePersonAnswered"]>("POST", "same-person/answer", body),
  /** What making `other` part of `person` would do, before anything changes; then doing it, with one Undo. */
  samePersonPreview: (person: string, other: string) => call<S["SamePersonPreview"]>("GET", `same-person/preview?person=${id(person)}&other=${id(other)}`),
  joinSamePerson: (body: S["SamePersonJoin"]) => call<S["SamePersonAnswered"]>("POST", "same-person/join", body),
  /** A side's people, each as that side sees them, and the saved people not on it (design 6.34). */
  sidePeople: (side: string) => call<S["SidePeople"]>("GET", `sides/${id(side)}/people`),
  /** The holidays of the workspace's calendar as one side keeps them (design 5.1). */
  sideHolidays: (side: string) => call<S["SideHolidays"]>("GET", `sides/${id(side)}/holidays`),
  /** Take a holiday off, work it, or follow the calendar again (observed null) on one work side. */
  setSideHoliday: (side: string, name: string, body: S["SideHolidayIn"]) => call<S["Applied"]>("POST", `sides/${id(side)}/holidays/${encodeURIComponent(name)}`, body),
  /** Every side a person is on, each with that side's own roles and facts, for their own page. */
  personMemberships: (person: string) => call<S["PersonMemberships"]>("GET", `people/${id(person)}/memberships`),
  addToSide: (side: string, body: S["MembershipJoinIn"]) => call<S["Applied"]>("POST", `sides/${id(side)}/people`, body),
  /** Changes what a person is on one side: only the fields sent change. */
  editMembership: (side: string, person: string, body: S["MembershipEdit"]) => call<S["Applied"]>("POST", `sides/${id(side)}/people/${id(person)}`, body),
  removeFromSide: (side: string, person: string) => call<S["Applied"]>("POST", `sides/${id(side)}/people/${id(person)}/remove`),
  editPerson: (p: string, body: S["PersonPatch"]) => call<S["PersonSaved"]>("POST", `people/${id(p)}`, body),
  addSetupPerson: (body: S["SetupPersonIn"]) => call<S["Created"]>("POST", "setup/people-add", body),
  peopleSuggestions: () => call<S["PeopleSuggestionsView"]>("GET", "setup/people-suggestions"),
  leaveOutSuggested: (body: S["PeopleLeaveOutIn"]) => call<S["Ok"]>("POST", "setup/people-suggestions/leave-out", body),
  previewPaste: (body: S["PeoplePasteIn"]) => call<S["PeoplePastePreview"]>("POST", "setup/people-paste/preview", body),
  pastePeople: (body: S["PeoplePasteIn"]) => call<S["PeoplePasteDone"]>("POST", "setup/people-paste", body),
  organizations: () => call<S["OrganizationView"][]>("GET", "organizations"),
  /** The teams, each with the people in it. */
  teams: () => call<S["TeamView"][]>("GET", "teams"),
  /** Puts a person on a team (one change, one Undo). */
  addTeamMember: (team: string, person: string) => call<S["Applied"]>("POST", `teams/${id(team)}/members/add`, { person }),
  /** Takes a person off a team, however the team came to name them. */
  removeTeamMember: (team: string, person: string) => call<S["Applied"]>("POST", `teams/${id(team)}/members/remove`, { person }),
  addOrganization: (body: Partial<S["OrganizationIn"]> & { name: string }) => call<S["Created"]>("POST", "organizations", body),
  editOrganization: (o: string, body: S["OrganizationPatch"]) => call<S["DetailsSaved"]>("POST", `organizations/${id(o)}`, body),
  removeOrganization: (o: string) => call<S["Ok"]>("POST", `organizations/${id(o)}/remove`),
  /** The organizations this one could be one with; what joining two would do, before anything changes; then doing it, with one Undo. */
  sameOrganizationChoices: (o: string) => call<S["SameOrganizationChoice"][]>("GET", `organizations/${id(o)}/same`),
  sameOrganizationPreview: (stays: string, goes: string) => call<S["SameOrganizationPreview"]>("GET", `organizations/${id(stays)}/same/${id(goes)}`),
  joinSameOrganization: (body: S["SameOrganizationJoin"]) => call<S["SameOrganizationJoined"]>("POST", "same-organization/join", body),
  restoreOrganization: (o: string) => call<S["Ok"]>("POST", `organizations/${id(o)}/restore`),
  /** Forget a person for good: their name becomes a marker, their details and earlier values are wiped; there is no Undo. */
  forgetPreview: (p: string) => call<S["PersonForgetPreview"]>("GET", `records/person/${id(p)}/forget`),
  forgetPerson: (p: string, body: S["PersonForget"]) => call<S["PersonForgotten"]>("POST", `records/person/${id(p)}/forget`, body),
  removePerson: (p: string) => call<S["Ok"]>("POST", `people/${id(p)}/remove`),
  /** The person opened an entry the assistant added: it is no longer new. */
  sawPerson: (p: string) => call<S["Ok"]>("POST", `people/${id(p)}/seen`),
  /** The person has the list open with these people in it: none of them is new any more. */
  sawPeople: (people: string[]) => call<S["Ok"]>("POST", "people-seen", { people }),
  /** Undo for one person the assistant added by itself; they are never added again. */
  takeBackPerson: (p: string) => call<S["PersonSaved"]>("POST", `people/${id(p)}/take-back`),
  personRemoval: (p: string) => call<S["PersonRemoval"]>("GET", `people/${id(p)}/removal`),
  restorePerson: (p: string) => call<S["Ok"]>("POST", `people/${id(p)}/restore`),
  addProject: (body: S["ProjectIn"]) => call<S["Created"]>("POST", "projects", body),
  editProject: (p: string, body: S["ProjectPatch"]) => call<S["DetailsSaved"]>("POST", `projects/${id(p)}`, body),
  /** The person's own part in a project (run, design or watch), with Undo through the change it returns. */
  setProjectRole: (p: string, role: S["ProjectRoleIn"]["role"]) =>
    call<S["Applied"]>("POST", `projects/${id(p)}/role`, { role }),
  removeProject: (p: string) => call<S["Ok"]>("POST", `projects/${id(p)}/remove`),
  restoreProject: (p: string) => call<S["Ok"]>("POST", `projects/${id(p)}/restore`),

  files: () => call<S["FileView"][]>("GET", "files"),
  /** What refers to a file: newer versions of it, working copies made from it and add-on records that name it. */
  fileUsedBy: (file: string) => call<S["FileUsedBy"]>("GET", `files/${id(file)}/used-by`),
  /** Rename a file or change its description, resting on the version read; Undo is through the change it returns. */
  editFile: (file: string, body: S["FileEdit"]) => saveWhole<S["FileChanged"]>(`files/${id(file)}/edit`, body),
  /** Take a file out of the list; its bytes stay, so Undo brings it back. */
  removeFile: (file: string, body: S["FileRemove"]) => call<S["FileChanged"]>("POST", `files/${id(file)}/remove`, body),
  /** Remove a file and delete its stored copy for good; there is no Undo. */
  forgetFile: (file: string, body: S["FileForget"]) => call<S["FileChanged"]>("POST", `files/${id(file)}/forget`, body),
  /** Puts Today's line about files that couldn't be read away, and brings it back. */
  putUnreadFilesAway: (files: string[]) => call<S["Ok"]>("POST", "files/unread/put-away", { files } satisfies S["UnreadFilesIn"]),
  putUnreadFilesBack: (files: string[]) => call<S["Ok"]>("POST", "files/unread/put-back", { files } satisfies S["UnreadFilesIn"]),
  fileKinds: () => call<S["FileKindView"][]>("GET", "file-kinds"),
  /** Where a file's bytes are, relative to the page like every other address. */
  fileContent: (file: string) => `api/files/${id(file)}/content`,
  uploadFile: (file: Blob & { name: string }, upload: FileUpload) => {
    const query = new URLSearchParams({ name: file.name, kind: upload.kind });
    if (upload.project) query.set("project", upload.project);
    if (upload.replaces) query.set("replaces", upload.replaces);
    if (upload.fromPerson) query.set("from_person", upload.fromPerson);
    if (upload.meta && Object.keys(upload.meta).length) query.set("meta", JSON.stringify(upload.meta));
    const type = file.type || "application/octet-stream";
    return slowSend<S["FileView"]>("POST", `files?${query.toString()}`, { headers: { "content-type": type }, body: file });
  },

  /** Keeps a picture as the workspace's logo and says its file name, which is then saved as the setting. */
  uploadLogo: (file: Blob) =>
    slowSend<S["LogoUploaded"]>("POST", "brand/logo", { headers: { "content-type": file.type || "application/octet-stream" }, body: file }),

  pluginActions: (kind?: string, record?: string) =>
    call<S["PersonActionView"][]>(
      "GET",
      kind && record ? `plugin-actions?kind=${id(kind)}&id=${id(record)}` : "plugin-actions",
    ),
  actionPreview: (name: string, body: S["ActionRun"]) =>
    call<S["ActionProposalView"]>("POST", `plugin-actions/${named(name)}/preview`, body),
  actionApply: (token: string, kept?: Record<string, boolean>, keptRequests?: Record<string, boolean>) => {
    const body: S["ActionApply"] = { token };
    if (kept) body.kept = kept;
    if (keptRequests) body.kept_requests = keptRequests;
    return call<S["ActionApplied"]>("POST", "plugin-actions/apply", body);
  },

  sync: () => call<S["SyncView"]>("GET", "sync"),
  handover: () => call<S["HandoverView"]>("GET", "sync/handover"),
  checkSyncNow: () => slow<S["HandoverView"]>("POST", "sync/check"),
  chooseCopy: (which: S["HandoverChoice"]["which"]) => call<S["HandoverView"]>("POST", "sync/handover", { which }),
  changeMindAboutCopy: () => call<S["HandoverView"]>("DELETE", "sync/handover"),
  jobs: () => call<S["JobView"][]>("GET", "jobs"),

  pluginToday: () => call<S["TodayLineView"][]>("GET", "plugin-today"),
  agenda: () => call<S["AgendaItemView"][]>("GET", "today/agenda"),
  /** A run of days from a day (today when none), each with its all-day and timed entries. */
  schedule: (from: string | null, days?: number) => {
    const query = [from ? `from=${id(from)}` : "", days ? `days=${days}` : ""].filter(Boolean).join("&");
    return call<S["ScheduleView"]>("GET", query ? `schedule?${query}` : "schedule");
  },
  /** One lane for each project that has something between a first day (the start of this week when none) and the end of a named range (the workspace's setting when none). */
  scheduleTimeline: (from: string | null, range: string | null) => {
    const query = [from ? `from=${id(from)}` : "", range ? `range=${id(range)}` : ""].filter(Boolean).join("&");
    return call<S["TimelineView"]>("GET", query ? `schedule/timeline?${query}` : "schedule/timeline");
  },
  /** What a connected calendar says about one event the app keeps no entry for; `start` picks the date of a repeating one. */
  scheduleEvent: (snapshot: string, start?: string) => call<S["ConnectedEventView"]>("GET", `schedule/events/${id(snapshot)}${start ? `?start=${id(start)}` : ""}`),
  agendaSpan: () => call<S["AgendaSpanView"]>("GET", "today/agenda-span"),
  /** Make the to-do a plain calendar entry is offered as: the person's own, due on the entry's day. */
  entryTodo: (entry: string) => call<S["EntryTodoMade"]>("POST", `events/${id(entry)}/todo`),
  /** Tie a to-do to the calendar entry proposed for it, as the person's own change with Undo. */
  tieTodo: (action: string) => call<S["TieDone"]>("POST", `actions/${id(action)}/tie`),
  /** Say the entry proposed for a to-do isn't its one: it isn't proposed again. Undo is `undoNotNowSuggestion`. */
  notThisEntry: (action: string) => call<S["NotNowDone"]>("POST", `actions/${id(action)}/not-this`),
  /** Record the people proposed for a calendar entry from its title as on it, as the person's own change with Undo. */
  confirmGuests: (entry: string) => call<S["GuestsDone"]>("POST", `events/${id(entry)}/guests/confirm`),
  /** Say the people proposed for an entry aren't the ones on it: that set isn't proposed again. Undo is `undoNotNowSuggestion`. */
  notTheseGuests: (entry: string) => call<S["NotNowDone"]>("POST", `events/${id(entry)}/guests/not-them`),
  /** Say an entry made from an input is the same appointment as the calendar event it was asked about (one entry, with Undo). */
  sameEntry: (entry: string) => call<S["GuestsDone"]>("POST", `events/${id(entry)}/same`),
  /** Say they are different: both stay and may clash. Undo is `undoNotNowSuggestion`. */
  notSameEntry: (entry: string) => call<S["NotNowDone"]>("POST", `events/${id(entry)}/not-same`),
  /** Keep a kind of suggestion for the morning brief (`quiet`) or stop offering it (`stop`), as the person's own yes; `show` is its undo. */
  chooseAttention: (kind: string, how: "quiet" | "stop" | "show") => call<S["AttentionChosen"]>("POST", `attention/${id(kind)}/${how}`),
  /** Keep showing a kind of suggestion: the question about it isn't raised again for a while. Undo is `undoNotNowSuggestion`. */
  keepShowing: (kind: string) => call<S["NotNowDone"]>("POST", `attention/${id(kind)}/keep`),
  todayLearning: () => call<S["LearningNoticeView"]>("GET", "today/learning"),
  thisWeek: () => call<S["ThisWeekView"]>("GET", "today/week"),
  /** The form of the brief that is due now, or the one named: the morning brief, the evening wrap-up or the Monday briefing. */
  /** The brief: the form due now or the one named, for every side or, with `side`, for that side alone. */
  brief: (form?: string, side?: string) => {
    const query = [form ? `form=${id(form)}` : "", side ? `side=${id(side)}` : ""].filter(Boolean).join("&");
    return call<S["BriefView"]>("GET", query ? `brief?${query}` : "brief");
  },
  /** Which of these to-dos are done or dropped by now, by id. */
  briefClosed: (todos: string[]) => call<S["BriefClosedView"]>("GET", `brief/closed?${todos.map((x) => `todo=${id(x)}`).join("&")}`),
  /** Confirm the goals for this week as the person's own; the answer holds what they replaced, which is Undo. */
  /** Dismiss the offer of this week's briefing, or take that back. */
  briefSeen: () => call<S["Ok"]>("POST", "brief/seen"),
  /** The assistant's reading of this week (or its rows by rules while it has not read it). */
  weekAhead: () => call<S["WeekAheadView"]>("GET", "week-ahead"),
  /** Ask the assistant to read this week again. */
  readWeekAhead: () => call<S["HandedOver"]>("POST", "week-ahead/read"),
  /** "Not this week": leave one thing out of the week's rows; the answer is what to send back to restore it. */
  setAsideWeekAhead: (source: string) => call<S["WeekAheadSetAsideKept"]>("POST", "week-ahead/set-aside", { source }),
  restoreWeekAhead: (previous: string[]) => call<S["Ok"]>("POST", "week-ahead/restore", { previous }),
  dismissWeekly: () => call<S["Ok"]>("POST", "brief/weekly/dismiss"),
  undismissWeekly: () => call<S["Ok"]>("POST", "brief/weekly/undismiss"),
  /** Ask the assistant to offer goals for this week: estimated first and held for the person's go above the amount to confirm. */
  offerGoals: () => call<S["HandedOver"]>("POST", "brief/goals/offer"),
  putGoals: (body: S["BriefGoalsIn"]) => call<S["BriefGoalsKept"]>("PUT", "brief/goals", body),
  /** Ask the assistant to draft this week's message to whoever the person reports to. */
  askBriefMessage: (body: S["BriefMessageAsk"]) => call<S["HandedOver"]>("POST", "brief/message", body),
  /** The person copied the message: the draft waiting is theirs as it is. */
  briefMessageCopied: () => call<S["Ok"]>("POST", "brief/message/copied"),
  /** Answer, once, who the Monday message is for: a person marked as someone to report to, or nobody (false takes it back). */
  briefMessageFor: (body: S["BriefMessageFor"]) => call<S["BriefMessageForSaved"]>("POST", "brief/message/for", body),
  /** The prep for a calendar entry, by rules: who is coming, what is open with each of them, the last time in touch. */
  meetingPrep: (entry: string, occurrence?: string | null) =>
    call<S["MeetingPrepView"]>("GET", `meetings/${id(entry)}/prep${occurrence ? `?occurrence=${encodeURIComponent(occurrence)}` : ""}`),
  /** Write down what happened at an entry, as the person's own words; no words says there is nothing to note. */
  captureMeeting: (entry: string, said?: Said, occurrence?: string | null) =>
    call<S["MeetingCaptured"]>("POST", `meetings/${id(entry)}/capture`, { ...answerBody(said), ...(occurrence ? { occurrence } : {}) }),
  undoCapture: (entry: string, capturedAt: string) => call<S["MeetingCaptured"]>("POST", `meetings/${id(entry)}/capture/undo`, { captured_at: capturedAt }),
  /** Ask the assistant to draft a prep note for an entry; it comes back as a draft on the entry's page. */
  askPrepNote: (entry: string, occurrence?: string | null) =>
    call<S["HandedOver"]>("POST", `meetings/${id(entry)}/prep-note`, { note: null, ...(occurrence ? { occurrence } : {}) }),
  /** What the records say about one person, each part with the words or record it rests on. */
  personMemory: (person: string) => call<S["PersonMemoryView"]>("GET", `people/${id(person)}/memory`),
  /** What came in lately, or within `window`; with a side, only from the mailboxes that serve it or none. */
  arrived: (side?: string, window?: { from: string; to: string } | null, quiet?: boolean) => {
    const asked = new URLSearchParams({ ...(side ? { side } : {}), ...(window ? { from: window.from, to: window.to } : {}), ...(quiet ? { quiet: "true" } : {}) }).toString();
    return call<S["InboxView"]>("GET", asked ? `today/arrived?${asked}` : "today/arrived");
  },
  acquisition: () => call<S["AcquisitionView"]>("GET", "today/acquisition"),
  checkArrived: () => slow<S["InboxCheckView"]>("POST", "today/arrived/check"),
  taskKinds: (kind?: string, record?: string) =>
    call<S["TaskKindView"][]>("GET", kind && record ? `task-kinds?kind=${id(kind)}&id=${id(record)}` : "task-kinds"),
  /** Start a kind of AI work; one that needs the person's note is started with it. */
  startTask: (name: string, about: S["RecordReference"] | null, note = "") =>
    call<S["TaskStarted"]>("POST", `task-kinds/${named(name)}/start`, { about, note }),

  /** The screens plugins add; with a project, only those its add-on shows on that project. */
  panels: (project?: string) => call<S["PanelView"][]>("GET", `panels${project ? `?project=${id(project)}` : ""}`),
  panelRows: (name: string, project?: string) =>
    call<S["PanelRow"][]>("GET", `panels/${named(name)}/rows${project ? `?project=${id(project)}` : ""}`),
  /** A document panel's blocks for the project in view, or the workspace; null when there is nothing to show yet. */
  panelDocument: (name: string, project?: string) =>
    call<S["DocumentView"]>("GET", `panels/${named(name)}/document${project ? `?project=${id(project)}` : ""}`),
  /** The person's views: named lists of projects inside one side (design 6.32). */
  views: () => call<S["WorkViewView"][]>("GET", "views"),
  addView: (body: S["ViewAddIn"]) => call<S["ViewApplied"]>("POST", "views", body),
  renameView: (view: string, body: S["ViewRenameIn"]) => call<S["ViewApplied"]>("POST", `views/${id(view)}/rename`, body),
  setViewProjects: (view: string, projects: string[]) => call<S["ViewApplied"]>("POST", `views/${id(view)}/projects`, { projects }),
  removeView: (view: string) => call<S["ViewApplied"]>("DELETE", `views/${id(view)}`),
  valueLists: () => call<S["ValueListView"][]>("GET", "lists"),
  /** The passwords and codes the app keeps, by name; no answer but `showPassword`'s holds a value. */
  passwords: () => call<S["PasswordsView"]>("GET", "passwords"),
  showPassword: (body: S["PasswordOf"]) => call<S["PasswordShown"]>("POST", "passwords/show", body),
  keepPassword: (body: S["PasswordKeepIn"]) => call<S["PasswordChanged"]>("POST", "passwords", body),
  notPassword: (body: S["PasswordOf"]) => call<S["PasswordChanged"]>("POST", "passwords/not-one", body),
  listAdd: (list: string, value: string, meant?: { tone?: S["ListSuggestionView"]["tone"]; meaning?: S["ListSuggestionView"]["meaning"] }) =>
    call<S["Applied"]>("POST", `lists/${named(list)}/add`, { value, ...(meant?.tone ? { tone: meant.tone } : {}), ...(meant?.meaning ? { meaning: meant.meaning } : {}) }),
  /** The tone, and for a status list the meaning, offered for a value being added. */
  listSuggestion: (list: string, value: string) =>
    call<S["ListSuggestionView"]>("GET", `list-suggestion?list=${encodeURIComponent(list)}&value=${encodeURIComponent(value)}`),
  listRename: (list: string, value: string, to: string) =>
    call<S["Applied"]>("POST", `lists/${named(list)}/rename`, { value, to }),
  listRetire: (list: string, value: string) => call<S["Applied"]>("POST", `lists/${named(list)}/retire`, { value }),
  deliveryCarriers: () => call<S["DeliveryCarriersView"]>("GET", "delivery-carriers"),
  editRecord: (body: S["RecordEdit"]) => call<S["Applied"]>("POST", "records/edit", body),
  /** What words typed for a repeat are read as, from the to-do's day; nothing is kept. */
  checkRepeat: (body: S["RepeatCheckIn"]) => call<S["RepeatCheckView"]>("POST", "repeats/check", body),
  /** Make a to-do repeat as the words say, with Undo. */
  setRepeat: (a: string, body: S["RepeatSetIn"]) => call<S["Applied"]>("POST", `actions/${id(a)}/repeat`, body),
  /** Stop a to-do repeating, with Undo; it stays as it is. */
  stopRepeat: (a: string) => call<S["Applied"]>("POST", `actions/${id(a)}/repeat/stop`),
  /** What words typed for a to-do's day are read as; nothing is kept. */
  checkTodoDay: (body: S["TodoDayCheckIn"]) => call<S["TodoDayView"]>("POST", "todos/day", body),
  /** The day or the repeat a to-do's title says, where it starts and what it means; nothing is kept. */
  readTodoTitle: (body: S["TodoTitleIn"]) => call<S["TodoTitleView"]>("POST", "todos/title", body),
  /** Add a to-do by hand as the person's own; the changes made are undone last first. */
  addTodo: (body: S["TodoAddIn"]) => call<S["TodoAdded"]>("POST", "todos", body),
  /** Whether the rest of today holds the to-dos due today or late, and what is proposed to move when it doesn't. */
  capacity: () => call<S["CapacityView"]>("GET", "capacity"),
  /** "Not now" on a suggestion line: it stays off until something about it changes. */
  notNowSuggestion: (key: string, until?: string) => call<S["NotNowDone"]>("POST", "suggestions/not-now", { key, ...(until ? { until } : {}) }),
  /** A renewal, expiry, warranty end, bill or deadline that is done or not needed goes from Today. Undo is `undoNotNowSuggestion`. */
  putDateReminderAway: (key: string, how: S["DateReminderIn"]["how"]) => call<S["NotNowDone"]>("POST", "date-reminders/put-away", { key, how }),
  /** Put off the chase of a sent question or a told to-do until a later day; Undo is `undoNotNowSuggestion` with the signal. */
  deferQuestion: (qid: string, until: string) => call<S["SnoozeDone"]>("POST", `questions/${id(qid)}/defer`, { until }),
  deferAction: (action: string, until: string) => call<S["SnoozeDone"]>("POST", `actions/${id(action)}/defer`, { until }),
  snoozeQuietPromise: (action: string, until: string) => call<S["SnoozeDone"]>("POST", `quiet-promises/${id(action)}/snooze`, { until }),
  quietFollowUp: (action: string) => call<S["QuietFollowUpView"]>("GET", `quiet-promises/${id(action)}/follow-up`),
  undoNotNowSuggestion: (signal: string) => call<S["Ok"]>("POST", `suggestions/not-now/${id(signal)}/undo`),
  /** A choice on a suggestion line, done at once; Undo takes it and what it changed back. */
  chooseSuggestion: (body: S["ChooseIn"]) => call<S["ChooseDone"]>("POST", "suggestions/choose", body),
  undoChoice: (signal: string) => call<S["Ok"]>("POST", `suggestions/choose/${id(signal)}/undo`),
  /** Why a promise exists: its words, who owes it to whom, its day, how it is known and what was heard since. */
  remind: (action: string, body: S["ReminderIn"]) => call<S["Applied"]>("POST", `reminders/${id(action)}`, body),
  promise: (action: string) => call<S["PromiseView"]>("GET", `promises/${id(action)}`),
  newsOff: (action: string, body: S["NewsOff"]) => call<S["Applied"]>("POST", `promises/${id(action)}/news/off`, body),
  correctPromise: (action: string, body: S["PromiseCorrection"]) => call<S["Applied"]>("POST", `promises/${id(action)}/correct`, body),
  kindView: (kind: string) => call<S["KindView"]>("GET", `kinds/${named(kind)}`),
  record: (kind: string, record: string) =>
    call<S["GenericRecordView"]>("GET", `record?kind=${id(kind)}&id=${id(record)}`),

  text: (kind: string, record: string, field: string, occurrence?: string | null) =>
    call<S["TextFieldView"]>("GET", `texts?kind=${id(kind)}&id=${id(record)}&field=${id(field)}${occurrence ? `&occurrence=${id(occurrence)}` : ""}`),
  editText: (body: S["TextEdit"]) => call<S["Applied"]>("POST", "texts/edit", body),
  textReview: (version: string) => call<S["TextReview"]>("GET", `text-versions/${id(version)}/review`),
  acceptText: (version: string, body: S["TextChoices"]) =>
    call<S["Applied"]>("POST", `text-versions/${id(version)}/accept`, body),
  discardText: (version: string, body: S["TextChoices"]) =>
    call<S["Applied"]>("POST", `text-versions/${id(version)}/discard`, body),

  workingCopyFormats: (kind: string, field: string) =>
    call<S["WorkingCopyFormatView"][]>("GET", `working-copies/formats?kind=${id(kind)}&field=${id(field)}`),
  workingCopies: (kind: string, record: string) =>
    call<S["WorkingCopyView"][]>("GET", `working-copies?kind=${id(kind)}&id=${id(record)}`),
  handOut: (body: S["WorkingCopyOut"]) => call<S["WorkingCopyView"]>("POST", "working-copies", body),
  /** The file's own bytes are the request body; its name goes in the address. */
  returnCopy: (copy: string, file: Blob & { name: string }) =>
    slowSend<S["TakenBack"]>("POST", `working-copies/${id(copy)}/return?name=${id(file.name)}`, {
      headers: { "content-type": file.type || "application/octet-stream" },
      body: file,
    }),
  dropCopy: (copy: string) => call<S["Ok"]>("POST", `working-copies/${id(copy)}/drop`),

  packs: () => slow<S["PacksView"]>("GET", "packs"),
  refreshPacks: () => slow<S["PacksView"]>("POST", "packs/refresh"),
  /** `own` marks the catalog as the person's own and unsigned; it is sent only when set. */
  addCatalog: (address: string, fingerprint: string, own = false) =>
    call<S["SettingsSaved"]>("POST", "packs/catalogs", { address, fingerprint, ...(own ? { own } : {}) } satisfies S["CatalogAddress"]),
  removeCatalog: (address: string, fingerprint: string) =>
    call<S["SettingsSaved"]>("POST", "packs/catalogs/remove", { address, fingerprint } satisfies S["CatalogAddress"]),
  giveReadToken: (name: string, body: S["PackTokenIn"]) => slow<S["SettingsSaved"]>("POST", `packs/${id(name)}/token`, body),
  /** The secrets each running add-on says it needs, and where each is read from; never a value. */
  addonSecrets: () => call<S["AddonSecretsView"][]>("GET", "addon-secrets"),
  /** Gives one secret an add-on needs, typed (kept on this computer) or as where it is kept. */
  giveAddonSecret: (plugin: string, secret: string, body: S["AddonSecretIn"]) =>
    call<S["SettingsSaved"]>("POST", `addons/${id(plugin)}/secrets/${id(secret)}`, body),
  /** Where the key that locks the backups is read from; never the key. */
  backupKey: () => call<S["BackupKeyView"]>("GET", "backup-key"),
  /** Gives the backup key: typed, made by the app (shown once in the answer's `made`), or as where it is kept. */
  setBackupKey: (body: S["BackupKeyIn"]) => call<S["BackupKeySaved"]>("POST", "backup-key", body),
  /** Where reminders reach the person when the app isn't open: the choice, the standing yes, the accounts, the exact words. */
  reminderWhere: () => call<S["ReminderWhereView"]>("GET", "reminders/where"),
  /** The person's yes for reminders going without asking (ends the one that stands, gives this one), with Undo. */
  giveReminderYes: (body: S["StandingYesIn"]) => call<S["Applied"]>("POST", "reminders/yes", body),
  /** Ends the standing yes for reminders, with Undo. */
  endReminderYes: () => call<S["Applied"]>("POST", "reminders/yes/end"),
  /** What notices that something needs the person are set to now; never the address they go to. */
  notifications: () => call<S["NotificationsView"]>("GET", "notifications"),
  /** What the open screen shows a browser notice for: a key for each item in Today's Decide group, and the notice's words. */
  notificationsWaiting: () => call<S["NotifyWaiting"]>("GET", "notifications/waiting"),
  /** Gives the person's own address for notices, typed (kept on this computer) or as where it is kept. */
  setNotifyWebhook: (body: S["NotifyWebhookIn"]) => call<S["SettingsSaved"]>("POST", "notifications/webhook", body),
  /** Picks the app notices go to, by its id from the list the notices view carries. */
  setNotifyApp: (body: S["NotifyAppIn"]) => call<S["SettingsSaved"]>("POST", "notifications/app", body),
  /** "Send me a test": the webhook gets the test note; for the browser the answer carries the words to show. */
  notMineToTrack: (kind: "action" | "question", id: string, body: S["NotMineIn"] = {}) =>
    call<S["NotMineDone"]>("POST", `not-mine/${kind}/${id}`, body),
  undoNotMine: (body: S["NotMineUndoIn"]) => call<S["NotMineUndone"]>("POST", "not-mine/undo", body),
  noticeMail: () => call<S["NoticeMailView"]>("GET", "notifications/mail"),
  giveNoticeMail: (body: S["NoticeMailYesIn"]) => call<S["Applied"]>("POST", "notifications/mail/yes", body),
  endNoticeMail: () => call<S["Applied"]>("POST", "notifications/mail/end"),
  testNoticeMail: () => slow<S["NoticeMailTestResult"]>("POST", "notifications/mail/test"),
  testNotify: (target: S["NotifyTestIn"]["target"]) => slow<S["NotifyTestResult"]>("POST", "notifications/test", { target } satisfies S["NotifyTestIn"]),
  /** Installs (or updates) an add-on from the release its catalog entry names. It isn't turned on, and it is used after a restart. */
  /** With `thenOn`, the screen turns the add-on on next: that turn-on is what the app takes in. */
  installPack: (name: string, thenOn = false) => slow<S["PackInstalled"]>("POST", `packs/${id(name)}/install${thenOn ? "?then_on=true" : ""}`),
  /** Leaves an add-on's newer version for now; Today offers a newer one again. */
  addonUpdateLater: (name: string) => call<S["Ok"]>("POST", `packs/${id(name)}/update/later`),
  addonUpdateLaterUndo: (name: string) => call<S["Ok"]>("POST", `packs/${id(name)}/update/later/undo`),
  /** Takes away an add-on the app installed from the screen; it has to be off first. Used after a restart. */
  removePack: (name: string) => slow<S["PackInstalled"]>("POST", `packs/${id(name)}/uninstall`),
  startAgainPack: (name: string) => call<S["PackStarted"]>("POST", `packs/${id(name)}/start-again`),
  /** The person's first go: starts every run waiting for it. */
  firstGo: () => call<S["FirstGoStarted"]>("POST", "runs/first-go"),
  sortingCost: () => call<S["SortingCostView"]>("GET", "watch/sorting-cost"),
  /** Adds an installed add-on to the ones that run; its code runs after the restart the person chooses. With Undo. */
  packOn: (name: string, fingerprint: string) =>
    call<S["SettingsSaved"]>("POST", `packs/${id(name)}/on`, { fingerprint } satisfies S["FingerprintIn"]),
  /** With `removing`, the first step of a removal: the removal that follows is what the app takes in. */
  packOff: (name: string, fingerprint: string, removing = false) =>
    call<S["SettingsSaved"]>("POST", `packs/${id(name)}/off${removing ? "?removing=true" : ""}`, { fingerprint } satisfies S["FingerprintIn"]),

  /** Leaves the add-ons that are installed and off as they are, so the setup guide stops asking about them. */
  leaveAddonsOff: () => call<S["Ok"]>("POST", "setup/addons/leave-off"),

  dataForms: () => call<S["DataFormView"][]>("GET", "data-forms"),
  dataFiles: (form: string, project?: string) =>
    call<S["DataFile"][]>("GET", `data-forms/${named(form)}/files${project ? `?project=${id(project)}` : ""}`),
  dataFile: (form: string, path: string, project?: string) =>
    call<S["DataFileView"]>(
      "GET",
      `data-forms/${named(form)}/file?path=${id(path)}${project ? `&project=${id(project)}` : ""}`,
    ),
  /** What the form's preview shows for one file now: a picture, text or a short document, or why it can't. */
  dataFormPreview: (form: string, path: string, project?: string) =>
    call<S["DataFormPreview"]>(
      "GET",
      `data-forms/${named(form)}/preview?path=${id(path)}${project ? `&project=${id(project)}` : ""}`,
    ),
  saveDataFile: (form: string, body: S["DataFileChange"]) =>
    call<S["DataFileSaved"]>("POST", `data-forms/${named(form)}/file`, body),
  removeDataFile: (form: string, body: S["DataFileChange"]) =>
    call<S["DataFileSaved"]>("POST", `data-forms/${named(form)}/remove`, body),
  /** Undo for a save or a removal: the layer's copy as it was (`before`), or none. */
  restoreDataFile: (form: string, body: S["DataFileRestore"]) =>
    call<S["DataFileSaved"]>("POST", `data-forms/${named(form)}/restore`, body),

  signIns: () => call<S["SignInView"][]>("GET", "sign-ins"),
  /** How a sign-in opened in the person's own browser went, by the ticket its start gave. */
  signInOutcome: (ticket: string) => call<S["SignInOutcome"]>("GET", `sign-ins/outcome/${encodeURIComponent(ticket)}`),
  /** The service's sign-in page; with `acting`, asking for the wider access that acting needs as well. With `turnOn` beside it,
   * acting is switched on for the account that comes back, once it is known and gave the access. */
  startSignIn: (name: string, acting = false, account?: string, awayFromApp = false, turnOn = false) => {
    const query = [acting ? "acting=true" : "", account ? `account=${encodeURIComponent(account)}` : "", awayFromApp ? "away_from_app=true" : "", turnOn ? "turn_on=true" : ""]
      .filter(Boolean)
      .join("&");
    return slow<S["SignInStarted"]>("POST", `sign-ins/${named(name)}/start${query ? `?${query}` : ""}`);
  },
  /** Acting was turned off for an account (its id as `watch.acting` names it): the service is asked to drop the wider access and the sign-in starts again for reading only. */
  stopActing: (name: string, account: string, awayFromApp = false) =>
    slow<S["SignInStopActing"]>(
      "POST",
      `sign-ins/${named(name)}/stop-acting?account=${encodeURIComponent(account)}${awayFromApp ? "&away_from_app=true" : ""}`,
    ),
  /** Signs out of a service: one account by its key, or every account when none is named. */
  signOut: (name: string, account?: string) =>
    slow<S["Ok"]>("DELETE", `sign-ins/${named(name)}${account ? `?account=${id(account)}` : ""}`),
  startSignInSources: (name: string) => slow<S["SignInView"]>("POST", `sign-ins/${named(name)}/sources`),
  saveSignInApp: (name: string, body: S["SignInApp"]) => call<S["SignInView"]>("POST", `sign-ins/${named(name)}/app`, body),
  setAsideSignInApp: (name: string) => call<S["SignInView"]>("POST", `sign-ins/${named(name)}/app/set-aside`),
  bringBackSignInApp: (name: string) => call<S["SignInView"]>("POST", `sign-ins/${named(name)}/app/bring-back`),

  settings: () => call<S["SettingsView"]>("GET", "settings"),
  personLookCost: () => call<S["PersonLookCostView"]>("GET", "knowledge/person-look-cost"),
  saveSettings: (body: S["SettingsSave"]) => call<S["SettingsSaved"]>("POST", "settings", body),
  setup: () => call<S["SetupView"]>("GET", "setup"),
  /** Keeps where the walkthrough stands on the server: its screen, that it was closed, or that it was finished. */
  /** Where the walkthrough's first result stands: the look back offered with its estimate, under way, or done. */
  firstPromises: () => call<S["FirstPromisesView"]>("GET", "setup/first-promises"),
  /** The go for the look back the walkthrough offered: everything it counted starts. */
  firstPromisesGo: () => call<S["IntakeStarted"]>("POST", "setup/first-promises/go"),
  keepWalkthrough: (body: S["WalkthroughIn"]) => call<S["WalkthroughView"]>("POST", "setup/walkthrough", body),
  me: () => call<S["MeView"]>("GET", "me"),
  /** Saves the person's name; `workspaceName`, when given, names the workspace after them while it still has its default. */
  saveMe: (fullName: string, workspaceName?: string) =>
    call<S["MeView"]>("POST", "me", workspaceName ? { full_name: fullName, workspace_name: workspaceName } : { full_name: fullName }),
  applyStepSettings: (step: string, fingerprint: string) =>
    call<S["SettingsSaved"]>("POST", `setup/${named(step)}/apply-settings`, { fingerprint }),
  skipStep: (step: string) => call<S["Ok"]>("POST", `setup/${named(step)}/skip`),
  reopenStep: (step: string) => call<S["Ok"]>("POST", `setup/${named(step)}/reopen`),
  templates: () => call<S["TemplateView"][]>("GET", "templates"),
  applyTemplate: (template: string) => call<S["TemplateApplied"]>("POST", "templates/apply", { id: template }),
  folderCheck: (path: string) => call<S["FolderCheckView"]>("GET", `setup/folder-check?path=${id(path)}`),
  /** The folders inside one, and with `files` (endings such as ".ics") the files that end that way. */
  /** With `top`, the level above every way down: the home folder and the other drives. */
  folders: (path?: string, files?: string[], top = false) => {
    const asked = [path ? `path=${id(path)}` : "", files && files.length > 0 ? `files=${id(files.join(","))}` : "", top ? "top=true" : ""].filter(Boolean);
    return call<S["FolderListView"]>("GET", `setup/folders${asked.length > 0 ? `?${asked.join("&")}` : ""}`);
  },
  saveBackupFolder: (body: S["BackupFolderAdd"]) => call<S["BackupFolderSaved"]>("POST", "setup/backup-folder", body),
  /** The person has the backup key the folder's choice made: the first copy is made now, locked. */
  backupFirst: () => call<S["FirstBackupStarted"]>("POST", "setup/backup-first"),
  backupKeyShow: () => call<S["BackupKeyMade"]>("POST", "setup/backup-key/show"),
  backupKeyReplace: (body: { fingerprint: string }) => call<S["BackupFolderSaved"]>("POST", "setup/backup-key/replace", body),
  removeBackupFolder: (body: S["BackupFolderRemove"]) => call<S["SettingsSaved"]>("DELETE", "setup/backup-folder", body),
  makeFolder: (body: S["FolderMake"]) => call<S["FolderMade"]>("POST", "setup/folders/new", body),
  cloudFolders: () => call<S["CloudFoldersView"]>("GET", "setup/backup-folders"),
  backupToCloudFolder: (body: S["CloudFolderChoice"]) => call<S["BackupFolderSaved"]>("POST", "setup/backup-folder/cloud", body),
  endpoints: () => call<S["EndpointView"][]>("GET", "ai/endpoints"),
  /** The same list, after looking again for the installed apps (the look made at the start is otherwise used). */
  endpointsRechecked: () => call<S["EndpointView"][]>("GET", "ai/endpoints?recheck=true"),
  aiModels: (body: S["AiModelsAsk"]) => slow<S["AiModelsView"]>("POST", "ai/models", body),
  checkAccount: (body: S["AiAccountCheck"]) => slow<S["AiAccountChecked"]>("POST", "ai/account-check", body),
  aiLocal: () => slow<S["LocalServerView"][]>("GET", "ai/local"),
  /** Which of the picked models has no price the app knows, so the form asks for it. */
  aiPricesMissing: (body: S["AiPricesAsk"]) => call<S["AiPricesMissing"]>("POST", "ai/prices/missing", body),
  addAccount: (body: S["AiAccountAdd"]) => call<S["SettingsSaved"]>("POST", "ai/accounts", body),
  aiAccounts: () => call<S["AiAccountView"][]>("GET", "ai/accounts"),
  aiSkills: () => call<S["AiSkillsView"]>("GET", "ai/skills"),
  aiRouting: () => call<S["AiRoutingView"]>("GET", "ai/routing"),
  /** The tiers the running add-ons declare for their own work, each mapped to an account and model or running on its fallback. */
  packTiers: () => call<S["PackTiersView"]>("GET", "ai/pack-tiers"),
  /** What one account's connection check involves, to price it with a model's price. */
  aiCheckSize: () => call<S["AiCheckSize"]>("GET", "ai/check-size"),
  changeAccount: (name: string, body: S["AiAccountChange"]) =>
    slow<S["SettingsSaved"]>("POST", `ai/accounts/${id(name)}`, body),
  /** What the check that comes with a change of account or model would cost, and whether one is offered at all. */
  switchEstimate: (name: string, body: S["AiAccountChange"]) =>
    slow<S["AiSwitchEstimate"]>("POST", `ai/accounts/${id(name)}/switch-estimate`, body),
  /** Makes the change and checks the new choice in the background; a failure comes to Today. */
  switchAndCheck: (name: string, body: S["AiAccountChange"]) =>
    slow<S["AiSwitched"]>("POST", `ai/accounts/${id(name)}/switch-check`, body),
  /** The checks that came with a switch and run now, and those that stopped before the end, with what each spent. */
  aiSwitches: () => call<S["AiSwitchProgress"][]>("GET", "ai/switches"),
  /** Stops the check of a tier's switch; the switch stays. */
  stopSwitchCheck: (tier: string) => call<S["Ok"]>("POST", `ai/switch/${id(tier)}/stop`),
  /** Puts a tier back as it was before the switch whose check didn't pass. */
  switchBack: (tier: string, fingerprint: string) =>
    call<S["SettingsSaved"]>("POST", `ai/switch/${id(tier)}/back`, { fingerprint } satisfies S["FingerprintIn"]),
  /** What an account's move to its service's own connection would sign in as, from what is known without a call. */
  accountMoveReadback: (name: string) => call<S["AiMoveReadback"]>("GET", `ai/accounts/${id(name)}/move`),
  /** Moves the account after the check on the new connection passed; a failed check leaves it as it was. */
  moveAccount: (name: string, fingerprint: string) =>
    slow<S["AiMoved"]>("POST", `ai/accounts/${id(name)}/move`, { fingerprint } satisfies S["FingerprintIn"]),
  /** Puts the move off for good: the line never comes back unasked. */
  moveAccountNotNow: (name: string) => call<S["Ok"]>("POST", `ai/accounts/${id(name)}/move/not-now`),
  /** What each account's service charged beside the app's own figure, per UTC day, for the accounts whose report is on. */
  aiCosts: () => call<S["AiCostsView"]>("GET", "ai/costs"),
  /** Puts off the Today line about a gap for exactly the days it counts now. */
  aiCostsNotNow: (account: string) => call<S["Ok"]>("POST", `ai/costs/${id(account)}/not-now`),
  /** The organization's keys, read with a billing key (pasted, by reference or the saved one), to pick the account's own from. */
  billingKeys: (name: string, body: S["BillingKeysRequest"]) =>
    call<S["BillingKeysView"]>("POST", `ai/accounts/${id(name)}/billing-keys`, body),
  /** Adds or changes the billing key, the picked key and the hours between reads; one small read first, nothing saved when it fails. */
  changeBilling: (name: string, body: S["BillingChange"]) =>
    call<S["SettingsSaved"]>("POST", `ai/accounts/${id(name)}/billing`, body),
  /** Puts off a line about an account's models (newer or price) until a different one appears. */
  modelWatchNotNow: (account: string, state: string) =>
    call<S["Ok"]>("POST", `ai/model-watch/${id(account)}/${id(state)}/not-now`),
  /** Keeps a switch whose check didn't pass. */
  keepSwitch: (tier: string) => call<S["Ok"]>("POST", `ai/switch/${id(tier)}/keep`),
  /** Keeps the sign-in an agent account now runs as, in place of the one recorded. */
  /** The person's yes to an account reading their work mail and notes; the answer carries what changed, for Undo. */
  allowWork: (name: string, fingerprint: string) =>
    call<S["SettingsSaved"]>("POST", `ai/accounts/${id(name)}/allow-work`, { fingerprint } satisfies S["FingerprintIn"]),
  keepIdentity: (name: string) => call<S["Ok"]>("POST", `ai/accounts/${id(name)}/identity/keep`),
  /** Removes an account; `takeOver` names the backup that does its work in its place. */
  removeAccount: (name: string, fingerprint: string, takeOver?: string, deleteSignIn?: boolean) =>
    call<S["SettingsSaved"]>("POST", `ai/accounts/${id(name)}/remove`, {
      fingerprint,
      ...(takeOver ? { take_over: takeOver } : {}),
      ...(deleteSignIn ? { delete_sign_in: true } : {}),
    } satisfies Partial<S["AiAccountRemove"]>),
  /** What measuring an account (or one of its models) would cost; nothing is run. */
  measureEstimate: (name: string, model?: string) =>
    slow<S["AiMeasureEstimate"]>("POST", `ai/skills/${id(name)}/estimate`, model ? ({ model, confirmed: false } satisfies S["AiMeasureIn"]) : undefined),
  /** Measures an account's model (or all of them) in the background; `confirmed` is the person's go above the amount they asked to be asked about. */
  measure: (name: string, body: S["AiMeasureIn"]) => slow<S["AiMeasureStarted"]>("POST", `ai/skills/${id(name)}/measure`, body),
  /** Stops the test of one of an account's models; what it finished is kept. */
  stopMeasure: (account: string, model: string) =>
    call<S["AiMeasureStopped"]>("POST", `ai/skills/${id(account)}/stop`, { model } satisfies Partial<S["AiMeasureIn"]>),
  testAi: () => slow<S["AiTestResult"][]>("POST", "ai/test"),
  /** Tests one account on its first model, whether or not any work uses it; with a tier and a model, with that tier's
   * kinds of work and their exact parameters, which is what lets the account stand in for it. */
  testAccount: (name: string, tier?: string, model?: string) => {
    const query = new URLSearchParams();
    if (tier) query.set("tier", tier);
    if (model) query.set("model", model);
    const text = query.toString();
    return slow<S["AiTestResult"][]>("POST", `ai/accounts/${id(name)}/test${text ? `?${text}` : ""}`);
  },

  /** The answer to the question of using another kind of work's account while the work's own is paused: yes runs the
   * waiting work on it until the reset, no keeps it waiting. */
  borrowAccount: (body: S["AiBorrowAnswer"]) => call<S["AiBorrowed"]>("POST", "ai/borrow", body),

  knowledge: () => call<S["KnowledgeView"][]>("GET", "knowledge"),
  knowledgeRules: () => call<S["RuleView"][]>("GET", "knowledge/rules"),
  ruleReview: () => call<S["RuleReviewView"]>("GET", "knowledge/rules/review"),
  /** "Not now" on the rules review line: the review leaves Today for its week, and no rule changes. */
  ruleReviewNotNow: () => call<S["RuleReviewPutOff"]>("POST", "knowledge/rules/review/not-now"),
  /** Takes a "Not now" back: the line is on Today again at once. */
  ruleReviewNotNowUndo: (signal: string) => call<S["Ok"]>("POST", `knowledge/rules/review/not-now/${id(signal)}/undo`),
};

export const EVENTS_PATH = "api/events";
