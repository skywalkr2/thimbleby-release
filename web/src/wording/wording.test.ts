// Every key the code uses is in the wording sheet, and every family of keys built at run time is complete.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import ts from "typescript";
import sheet from "./en.json";
import schema from "../api/openapi.json";
import { holdsRawData, leaksInternals } from "../lib/raw-data";

const words = sheet as Record<string, string>;
const root = join(__dirname, "..");

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) && !name.endsWith(".d.ts") ? [path] : [];
  });
}

const code = sources(root).map((p) => readFileSync(p, "utf-8")).join("\n");

test("the wording sheet holds each key once, so no entry quietly replaces another", () => {
  const text = readFileSync(join(__dirname, "en.json"), "utf8");
  const keys = [...text.matchAll(/^\s*"([^"]+)":/gm)].map((m) => m[1]);
  const seen = new Set<string>();
  const twice = keys.filter((key) => (seen.has(key) ? true : (seen.add(key), false)));
  expect(twice).toEqual([]);
});

test("every literal key exists", () => {
  const used = new Set<string>();
  for (const m of code.matchAll(/\bt\(\s*"([a-z_]+(?:\.[a-z_]+)+)"/g)) used.add(m[1]);
  for (const m of code.matchAll(/\?\s*"([a-z_]+(?:\.[a-z_]+)+)"\s*:\s*"([a-z_]+(?:\.[a-z_]+)+)"/g)) {
    used.add(m[1]);
    used.add(m[2]);
  }
  const plural = new Set<string>();
  for (const m of code.matchAll(/\btn\(\s*"([a-z_]+(?:\.[a-z_]+)+)"/g)) plural.add(m[1]);
  // A key chosen by a condition and said with `tn` is a plural pair, whichever it is.
  const missing = [...used].filter((k) => !(k in words) && !plural.has(k) && !(`${k}.one` in words && `${k}.other` in words));
  const missingPlural = [...plural].flatMap((k) => [`${k}.one`, `${k}.other`]).filter((k) => !(k in words));
  expect(missing).toEqual([]);
  expect(missingPlural).toEqual([]);
});

test("key families built at run time are complete", () => {
  const s = (
    schema as {
      components: {
        schemas: Record<string, { properties: Record<string, { enum?: string[]; items?: { enum?: string[] }; additionalProperties?: boolean | { enum?: string[] } }> }>;
      };
    }
  ).components.schemas;
  const roles = s.EndpointView.properties.model_roles.additionalProperties;
  const modelRoles = typeof roles === "object" ? (roles.enum ?? []) : [];
  expect(modelRoles.length).toBeGreaterThan(0);
  const states = s.ChangeItem.properties.state.enum ?? [];
  const opStatuses = s.OpView.properties.status.enum ?? [];
  const expected = [
    // Work the assistant finished reads as Done, whatever state its request is in.
    ...states.filter((x) => x !== "review").map((x) => `changes.state.${x}`),
    ...opStatuses.map((x) => `op.status.${x}`),
    "op.status.owner",
    ...["all", "decision"].map((x) => `changes.filter.${x}`),
    ...["connecting", "live", "offline"].filter((x) => x !== "live").map((x) => `live.${x}`),
    ...["next", "previous", "primary", "send_back", "copy", "edit", "move", "undo", "hand_in", "ask", "show_new", "help"].map((x) => `help.${x}`),
    ...["notes", "other"].map((x) => `task.${x}`),
    ...["project", "other"].map((x) => `stages.group.${x}`),
    ...["you", "rule", "undo"].map((x) => `stages.by_${x}`),
    "changes.second.other_account",
    "changes.second.same_account",
    ...["ok", "failed"].map((x) => `setup.job_${x}`),
    "setup.job_other",
    ...["workspace", "work", "ai", "mail", "backup", "people", "template", "first_note", "addons"].flatMap((x) => [`setup_step.${x}`, `setup_step.${x}.explanation`]),
    // The welcome is the top of the first screen: the server may still name it, and the screen shows the You words.
    ...(s.WalkthroughView.properties.step.enum ?? []).filter((x) => x !== "welcome").flatMap((x) => [`walkthrough.screen.${x}`, `walkthrough.why.${x}`]),
    ...["done", "skipped", "skipped_none_added"].map((x) => `walkthrough.state.${x}`),
    ...["done", "skipped", "skipped_none_added", "todo"].map((x) => `walkthrough.done.${x}`),
    ...["not_installed", "off", "restart", "problem", "ready"].map((x) => `walkthrough.mail.state.${x}`),
    ...(s.PackSummary.properties.reads.items?.enum ?? []).map((x) => `walkthrough.mail.reads.${x}`),
    ...modelRoles.map((x) => `welcome.ai.role.${x}`),
    ...["stdin", "file"].map((x) => `welcome.ai.packet_via.${x}`),
    ...["stdout", "outbox"].map((x) => `welcome.ai.output_via.${x}`),
    ...["open", "internal", "restricted"].map((x) => `welcome.ai.data.${x}`),
    ...["number", "integer"].map((x) => `settings.invalid.${x}`),
    ...["auth", "refused", "outage", "offline", "unavailable"].map((x) => `acts.folders.reason.${x}`),
    ...(s.AskView.properties.state.enum ?? []).map((x) => `ask.state.${x}`),
    ...(s.AutoClosedView.properties.change.enum ?? []).map((x) => `sources.closed.change.${x}`),
    ...(s.SilentCloseView.properties.how.enum ?? []).map((x) => `sources.silent.how.${x}`),
    ...(s.SinceEntryView.properties.act.enum ?? []).flatMap((x) => [`since.act.${x}`, `since.subject.${x}`, `queue.since.count.${x}`]),
    "since.changed.you",
    "since.changed.other",
    ...(s.SinceEntryView.properties.because.enum ?? []).map((x) => `since.why.${x}`),
    ...(s.HandledRow.properties.kind.enum ?? []).map((x) => `handled.kind.${x}`),
    ...(s.HandledView.properties.tab.enum ?? []).flatMap((x) => [`handled.tab.${x}`, `handled.explain.${x}`, `handled.empty.${x}`]),
    ...(s.HandledRow.properties.item.enum ?? []).flatMap((x) => [`handled.item.${x}`, `handled.item_group.${x}`]),
    ...(s.HandledView.properties.group.enum ?? []).map((x) => `handled.group.${x}`),
    ...(s.SettingProposalView.properties.status.enum ?? []).filter((x) => x !== "open").map((x) => `ask.proposal.${x}`),
    ...(s.ReportView.properties.status.enum ?? []).filter((x) => x !== "draft").map((x) => `ask.report_status.${x}`),
    ...(s.SignInView.properties.status.enum ?? []).map((x) => `sign_in.status.${x}`),
    ...(s.ActView.properties.status.enum ?? []).flatMap((x) => [`outgoing.state.${x}`, `outgoing.state_long.${x}`]),
    ...(s.ActView.properties.kind.enum ?? []).flatMap((x) => [
      `outgoing.title.${x}`,
      `outgoing.what.${x}`,
      `outgoing.confirm.${x}`,
      `outgoing.confirm.again.${x}`,
      `outgoing.today.uncertain.${x}`,
    ]),
    ...(s.ActFailureView.properties.kind.enum ?? []).map((x) => `outgoing.failure.${x}`),
    ...(s.ActRecipientView.properties.reasons.items?.enum ?? []).map((x) => `outgoing.callout.${x}`),
    ...(s.ActRecipientView.properties.role.enum ?? []).map((x) => `outgoing.role.${x}`),
    ...["channel", "target", "about", "account", "content", "template"].map((x) => `outgoing.changed.${x}`),
    ...["reply", "reply_all", "forward"].flatMap((x) => [`outgoing.title.message.${x}`, `outgoing.what.message.${x}`]),
    ...["archive", "move", "label", "mark_read"].flatMap((x) => [`outgoing.title.mailbox.${x}.one`, `outgoing.title.mailbox.${x}.other`]),
    ...["accepted", "tentative", "declined", "propose"].flatMap((x) => [`outgoing.title.calendar.answer.${x}`, `outgoing.answer_line.${x}`, `acts.answer.${x}`]),
    "outgoing.title.calendar.create",
    "outgoing.what.calendar.create",
    "outgoing.what.calendar.answer",
    ...(s.DataFile.properties.layer.enum ?? []).map((x) => `dataform.layer.${x}`),
    ...["done", "failed", "refused", "expired", "different"].map((x) => `sign_in.return.${x}`),
    ...(s.SamePersonAsk.properties.why.enum ?? []).flatMap((x) => [`person.same.why.${x}`, `queue.same_person.meta.${x}`]),
    ...["name", "name_about", "address", "address_about"].map((x) => `person.on_file.${x}`),
    ...["first_name", "relation", "role", "role_note", "org", "team", "stance", "why_they_matter", "since", "dates"].map((x) => `person.same.field.${x}`),
    ...["action", "fact", "question", "event", "act", "source", "file", "team", "project", "series", "note", "rule", "reach", "other"].flatMap((x) => [`person.same.moves.${x}.one`, `person.same.moves.${x}.other`]),
    "op.note.under",
    "op.note.none",
    ...["email", "calendar", "change", "note", "pasted"].flatMap((x) => [`fact.src.kind.${x}`, `fact.src.kind_a.${x}`]),
    ...["due", "target", "org", "to", "text", "how_to_reach", "why_they_matter"].map((x) => `field.${x}`),
    "record.by_assistant.unnamed",
    ...(s.KnowsTerm.properties.confidence.enum ?? []).map((x) => `knows.confidence.${x}`),
    ...["status", "phase", "target", "owner", "summary"].map((x) => `knows.unknown.${x}`),
    ...["pasted", "email", "calendar", "change", "note", "task", "other"].map((x) => `knows.kind.${x}`),
    ...(s.AiState.properties.state.enum ?? []).filter((x) => x !== "ok").flatMap((x) => ["title", "todo"].map((y) => `ai.${x}.${y}`)),
    ...["action.add", "action.close", "question.add", "question.done", "fact", "note", "record.set", "record.log", "person.add"].map((x) => `op.${x}`),
  ];
  expect(expected.filter((k) => !(k in words))).toEqual([]);
});

test("the mail step never says personal mail is set aside", () => {
  const step = Object.entries(words).filter(([key]) => key.startsWith("walkthrough.mail.sorting") || key === "walkthrough.mail.set_aside");
  expect(step.map(([key]) => key)).toEqual(expect.arrayContaining(["walkthrough.mail.sorting", "walkthrough.mail.sorting_hint"]));
  expect(step.filter(([, text]) => /personal/i.test(text))).toEqual([]);
  expect(words["walkthrough.mail.sorting"]).toBe("Set aside newsletters, sales and mailing lists");
  expect(words["walkthrough.mail.sorting_hint"]).toMatch(/Uncertain messages stay with you\.$/);
});

test("no internal terms reach the screen", () => {
  const internal = /\b(changeset|op|ops|ledger|tier|payload|held)\b/i;
  const leaks = Object.entries(words).filter(([, text]) => internal.test(text.replace(/\{\w+\}/g, "")));
  expect(leaks).toEqual([]);
});

// The same patterns as the server's wording check (api/screen_text.py): text the screen shows never names a settings
// file, a secret reference, a settings key, a manifest field or a command. The settings files' names and the command
// line's subcommands are listed here by hand; a server test checks that this list is the command line's own (a source
// checkout's private sandbox command aside).
const SETTINGS_FILES = ["workspace", "server", "storage", "ai", "dispatch", "checks", "language", "ui", "stages", "rules", "watch", "steward", "updates"];
const COMMANDS = [
  "ai",
  "backup",
  "check-secure-connection",
  "config",
  "erase",
  "evaluate",
  "export",
  "import",
  "init",
  "install",
  "open",
  "pack",
  "restore",
  "selfcheck",
  "serve",
  "start",
  "sync",
  "takeover",
  "template",
  "update",
  "update-step",
];
const VCS = "pull|push|commit|clone|checkout|status|add|merge|rebase|fetch|log|diff|reset|stash|init|config|remote|tag|branch";

/** Entries that may name a command. None does now: no screen offers one to type. */
const COMMAND_ALLOWED = new Set<string>();

function wordingProblems(text: string): string[] {
  const found: string[] = [];
  for (const m of text.matchAll(/\S*\.ya?ml\b/g)) found.push(`names a settings file: ${m[0]}`);
  for (const m of text.matchAll(/\bsettings? files?\b/gi)) found.push(`names a settings file: ${m[0]}`);
  for (const m of text.matchAll(/\b(?:env|keychain):|\bfile:\/|\bfile:~/g)) found.push(`names a secret reference: ${m[0]}`);
  for (const m of text.matchAll(/\b(?:requires|provides)\.[a-z_]+|\bplugin_api\b/g)) found.push(`names a manifest field: ${m[0]}`);
  const key = new RegExp(`(?<![\\w.-])(?:${SETTINGS_FILES.join("|")})(?:\\.[A-Za-z_][\\w-]*)+(?![\\w-])`, "g");
  for (const m of text.matchAll(key)) found.push(`names a settings key: ${m[0]}`);
  for (const m of text.matchAll(/\bcockpit ([a-z][a-z-]*)/g)) if (COMMANDS.includes(m[1])) found.push(`names a command: ${m[0]}`);
  const other = new RegExp(`\\buv (?:run|sync|lock|pip|tool)\\b|\\bnpm [a-z]+|\\bgit (?:${VCS})\\b`, "g");
  for (const m of text.matchAll(other)) found.push(`names a command: ${m[0]}`);
  return found;
}

test("the wording check finds what it should and lets look-alikes through", () => {
  expect(wordingProblems("see ai.yaml").length).toBeGreaterThan(0);
  expect(wordingProblems("The settings file refers to it, and your Settings Files too")).toHaveLength(2);
  expect(wordingProblems("use env:NAME or file:/path")).toHaveLength(2);
  expect(wordingProblems("raise ai.budgets.per_run_usd")).toHaveLength(1);
  expect(wordingProblems("requires.secrets and plugin_api")).toHaveLength(2);
  expect(wordingProblems("run `cockpit serve` or uv run pytest")).toHaveLength(2);
  expect(wordingProblems("e.g. example.com, notes.md, version 1.2.3, and the end.")).toEqual([]);
  expect(wordingProblems("the cockpit restarts; git history stays")).toEqual([]);
});

test("no entry names a settings file, a secret reference, a settings key, a manifest field or a command", () => {
  const leaks = Object.entries(words).flatMap(([name, text]) =>
    wordingProblems(text)
      .filter((p) => !(COMMAND_ALLOWED.has(name) && p.startsWith("names a command")))
      .map((p) => `${name}: ${p}`),
  );
  expect(leaks).toEqual([]);
});

// With the assistant's default name, a line that says "{assistant}" would read "Assistant is on it", as if it were a name.
// Every such entry has an `.unnamed` variant that says "your assistant", and a variant never names the assistant itself.
test("every entry that names the assistant has a variant for an assistant that was never named", () => {
  const named = Object.entries(words).filter(([key, text]) => !key.endsWith(".unnamed") && text.includes("{assistant}"));
  expect(named.map(([key]) => key).filter((key) => !(`${key}.unnamed` in words))).toEqual([]);
  const variants = Object.entries(words).filter(([key]) => key.endsWith(".unnamed"));
  expect(variants.filter(([, text]) => text.includes("{assistant}")).map(([key]) => key)).toEqual([]);
  expect(variants.filter(([key]) => !(key.slice(0, -".unnamed".length) in words)).map(([key]) => key)).toEqual([]);
});

test("a variant keeps the placeholders of the line it stands in for", () => {
  const holes = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).filter((name) => name !== "assistant").sort();
  const off = Object.entries(words)
    .filter(([key]) => key.endsWith(".unnamed"))
    .filter(([key, text]) => JSON.stringify(holes(text)) !== JSON.stringify(holes(words[key.slice(0, -".unnamed".length)] ?? "")))
    .map(([key]) => key);
  expect(off).toEqual([]);
});

test("no entry of the sheet shows raw data: no braces around a quoted key and no data structure in a line", () => {
  const raw = Object.entries(words).filter(([, text]) => holdsRawData(text));
  expect(raw.map(([key]) => key)).toEqual([]);
});

// Check U13: no message, title or label shows JSON, an id of the app's own or a raw mail header.
test("no entry of the sheet carries a record id or a raw mail header", () => {
  const leaking = Object.entries(words).filter(([, text]) => leaksInternals(text));
  expect(leaking.map(([key]) => key)).toEqual([]);
});

// The setup path (the first-run review's N5): what a person with no IT background reads while setting the app up. No time
// zone id, language tag, secret reference, IMAP, port, TLS, token, CLI or command; what has to stay technical lives under
// Advanced, in keys that say so (`.advanced.`). The server's test (tests/test_setup_path_words.py) reaches the labels and
// descriptions that come from config schemas, connectors and add-on manifests; this one reaches the wording sheet.
const SETUP_PREFIXES = [
  "walkthrough.",
  "welcome.",
  "setup_step.",
  "start.",
  "settings.key.",
  "settings.group.",
  "settings.section.",
  "settings.option.",
  "sign_in.",
  "secret.",
  "folders.",
  "notices.",
  "timezone.",
  "queue.empty",
  "money.",
];
const SETUP_TERMS: [string, RegExp][] = [
  ["a time zone id", /\b(?:Africa|America|Antarctica|Arctic|Asia|Atlantic|Australia|Europe|Indian|Pacific)\/[A-Za-z_]+/],
  ["a language tag", /\b[a-z]{2,3}-[A-Z]{2}\b/],
  ["a secret reference", /\b(?:env|keychain):|\bfile:\/|\bfile:~/],
  ["IMAP", /\bIMAP\b/i],
  ["a port", /\bports?\b/i],
  ["TLS", /\bTLS\b/],
  ["a token", /\btokens?\b/i],
  ["the command line", /\bCLI\b|\bcommands?\b/i],
];
const setupProblems = (text: string): string[] => SETUP_TERMS.filter(([, pattern]) => pattern.test(text)).map(([name]) => name);

test("the setup-path check finds a technical word and lets look-alikes through", () => {
  for (const text of ["such as Europe/Paris", "as en-US", "env:NAME", "its IMAP host", "the port", "over TLS", "about 4,000 tokens", "the CLI", "its command"]) {
    expect(setupProblems(text).length, text).toBeGreaterThan(0);
  }
  for (const text of ["Yes/No and/or", "A report on transport", "Pick the city nearest you.", "American or British spelling", "Commanding views"]) {
    expect(setupProblems(text), text).toEqual([]);
  }
});

test("no entry on the setup path names a time zone id, a language tag, a secret reference, IMAP, a port, TLS, a token, the CLI or a command", () => {
  const leaks = Object.entries(words)
    .filter(([key]) => SETUP_PREFIXES.some((p) => key.startsWith(p)) && !key.split(".").includes("advanced"))
    .flatMap(([key, text]) => setupProblems(text).map((p) => `${key}: ${p}`));
  expect(leaks).toEqual([]);
});

// Before an op is decided it says what it would do, never that it did it (design 7.6): every op that says what was done has
// a conditional twin that starts with "Would", and a past-tense review title for one thing says what the assistant did.
test("every op that says what was done has a conditional twin, 'Would …', for the time before it is decided", () => {
  const done = Object.keys(words).filter((k) => k.startsWith("op.") && !/^op\.(status|because|show_source|hide_source|undo_this|do_anyway|meta|would)\b/.test(k));
  expect(done.filter((k) => !(`op.would.${k.slice(3)}` in words))).toEqual([]);
  const twins = Object.entries(words).filter(([k]) => k.startsWith("op.would."));
  expect(twins.filter(([k]) => !(`op.${k.slice("op.would.".length)}` in words)).map(([k]) => k)).toEqual([]);
  expect(twins.filter(([, text]) => !/^Would /.test(text)).map(([k]) => k)).toEqual([]);
});

test("a review title for one thing the assistant did is in the past tense and names the assistant", () => {
  const did = Object.entries(words).filter(([k]) => k.startsWith("queue.review.did.") && !k.endsWith(".unnamed"));
  expect(did.length).toBeGreaterThan(0);
  expect(did.filter(([, text]) => !text.startsWith("{assistant} ") || !text.includes("{item}")).map(([k]) => k)).toEqual([]);
  expect(did.filter(([, text]) => /^\{assistant\} (add|close|drop|move|mark|take|ask|file|record)\b/i.test(text)).map(([k]) => k)).toEqual([]);
});

// Money has no picker: every amount is in US dollars, and the first amount of a screen or its field label says so in
// plain words rather than with a code (design Part 7, "Money has no picker").
test("amounts are labeled as US dollars in plain words where a currency is named", () => {
  for (const key of ["setup.budget", "welcome.spend.intro", "settings.group.ai.budgets", "addons.intro", "addons.costs_hint"]) {
    expect(words[key], key).toContain("US dollars");
  }
  expect(Object.entries(words).filter(([, text]) => /\bUSD\b/.test(text)).map(([key]) => key)).toEqual([]);
});

// Dropping is not finishing (design 7.7, 6.9; the designer's lessons 9 and point 10): a drop says the item is no longer
// needed and credits no one, so "Drop" stays its own word on every button, menu entry and toast that offers or reports
// it, and never reads as Remove, Delete or Done.
test("Drop stays a distinct word from Done wherever it is offered or reported", () => {
  const offers = ["action.drop", "action.drop_go", "question.drop", "question.drop_go", "conversation.drop", "conversation.drop_named", "review.drop_all", "queue.choice.drop", "queue.held.a.drop"];
  expect(offers.filter((key) => !/^Drop\b/.test(words[key] ?? "")).map((key) => `${key}: ${words[key]}`)).toEqual([]);
  const reports = ["toast.action_dropped", "toast.question_dropped", "queue.reply.dropped_toast", "queue.choice.done.drop", "repeat.ended.dropped", "conversation.toast.dropped", "sources.silent.how.dropped"];
  expect(reports.filter((key) => !/dropped/i.test(words[key] ?? "")).map((key) => `${key}: ${words[key]}`)).toEqual([]);
  // Nothing about dropping reads as removing, deleting or finishing, and Done never says dropped.
  const blurred = Object.entries(words).filter(([key, text]) => /drop/i.test(key) && !/^op\./.test(key) && /\b(remove|removed|delete|deleted|done|finished|completed|resolved)\b/i.test(text));
  expect(blurred.map(([key, text]) => `${key}: ${text}`)).toEqual([]);
  const done = Object.entries(words).filter(([key]) => /(^|\.)done$/.test(key));
  expect(done.filter(([, text]) => /drop/i.test(text)).map(([key]) => key)).toEqual([]);
});

// Setup is for a person with no IT background, who has no idea what a workspace is: no screen of the walkthrough says it.
test("no wording the walkthrough uses says workspace", () => {
  const said = Object.entries(words)
    .filter(([key]) => /^(walkthrough|welcome|setup_step|setup_line)\./.test(key))
    .filter(([, text]) => /workspace/i.test(text));
  expect(said.map(([key]) => key)).toEqual([]);
});

test("the walkthrough's title is Getting started", () => {
  expect(words["walkthrough.title"]).toBe("Getting started");
});

// The Settings cut: the pages and the topics of Advanced are named in plain words, short, and never after a code prefix,
// an id or a word of the files. The same holds for the labels of the settings placed on them
// (tests/test_settings_cut.py reaches those, because only the server knows which settings are placed).
const FILE_WORDS = /^Ui |^Watch |^Steward |PRJ-|PER-|tasks\.|json|tier/;

test("the headings of Settings' pages and Advanced's topics are short and use no word of the files", () => {
  const headings = Object.entries(words).filter(([key]) => key.startsWith("settings.section.") || key.startsWith("settings.topic."));
  expect(headings.length).toBeGreaterThanOrEqual(18);
  for (const [key, text] of headings) {
    expect(text.length, key).toBeLessThanOrEqual(60);
    expect(text, key).not.toMatch(FILE_WORDS);
  }
  for (const topic of ["ai", "backups", "appearance", "learns", "followups", "notices", "filing", "mail", "meetings"]) {
    expect(words[`settings.topic.${topic}`], topic).toBeTruthy();
  }
});

test("no status or action reads Stale or On hold: a to-do not touched in a while says so, and a held one is Paused", () => {
  const found = Object.entries(words).filter(([, value]) => /^stale\b/i.test(value) || /\bon hold\b|\btake off hold\b/i.test(value));
  expect(found).toEqual([]);
  expect(words["queue.pill.stale"]).toBe("Not touched in a while");
  expect(words["value.status.held"]).toBe("Paused");
});

test("the setup step about work says the own life once, and names no option that doesn't exist", () => {
  expect(words["walkthrough.work.always"]).toBe("Your own life is always included.");
  expect(words["walkthrough.work.also_note"]).not.toMatch(/own life/i);
  expect(words["walkthrough.why.work"]).not.toMatch(/own life/i);
  expect(Object.values(words).filter((v) => /just my own life/i.test(v))).toEqual([]);
});

test("the welcome line names the assistant as the person's assistant and ends its sentence", () => {
  expect(words["walkthrough.welcome.line"]).toMatch(/^\{assistant\}, your assistant, reads .*owed\.$/);
});

test("lists say Underway one way, Stop offering for retiring, and what a tone chip is for", () => {
  expect(words["lists.meaning.open"]).toBe("Underway");
  expect(words["lists.looks"]).toBe("Shown as: {tone}");
  expect(Object.values(words).filter((v) => /\bUnder way\b/.test(v))).toEqual([]);
});

test("the setup guide's side is called where they belong, and no setup people wording says Side", () => {
  expect(words["walkthrough.people.side_label"]).toBe("Where they belong");
});

test("one word says that something waits on the person: a state or a pill says Needs you, and Waiting for you is left to sentences", () => {
  const found = Object.entries(words).filter(([, value]) => /^waiting for you$/i.test(value.trim()));
  expect(found).toEqual([]);
  for (const key of ["op.status.held", "text.status.pending", "queue.pill.waiting", "conversation.op.held", "changes.state.needs_you"]) expect(words[key]).toBe("Needs you");
});

// The app will open in its own window, so no on-screen wording names a browser. A key made only for developers (its name starts
// with `dev.` or `internal.`) may still say it; none does today. Notifications and pop-ups are worded for "this computer".
const DEVELOPER_ONLY = /^(dev|internal)\./;

test("no on-screen wording names the browser", () => {
  const found = Object.entries(words).filter(([key, value]) => !DEVELOPER_ONLY.test(key) && /\bbrowsers?\b/i.test(value));
  expect(found).toEqual([]);
  expect(words["notices.browser.title"]).toBe("This computer");
});

test("the words for a blocked copy, a blocked pop-up and the notification states don't name the browser either", () => {
  for (const key of Object.keys(words).filter((k) => /copy_blocked$|^sign_in\.window\.blocked$|^notify\.|^notices\.(test_shown|browser)\./.test(k))) {
    expect(words[key], key).not.toMatch(/browser/i);
  }
});

test("the Quick links section is named, and Your pages is gone from the sheet", () => {
  expect(words["settings.section.links"]).toBe("Quick links");
  expect(words["pages.intro"]).toBe("Sites you open every day, shown in the menu under your initials at the top right. {assistant} doesn't read them.");
  expect(Object.values(words).filter((v) => /\byour pages\b/i.test(v))).toEqual([]);
});

test("an amount is written through the sheet's one entry, and no screen builds its own dollar sign", () => {
  expect(words["money.usd"]).toBe("${amount}");
  const own = [...code.matchAll(/`\$\$\{|"\$"\s*\+|\.toFixed\(2\)/g)].map((m) => m[0]);
  expect(own).toEqual([]);
});

// The app speaks as itself or as the assistant, never as "we": nothing on screen says there is a team behind it that
// copies, checks or finds things. The entries that quote the person's own phrases (the relations they name, the list of
// words that mark a sentence as the person's own) are the only ones that may say "we", "us" or "our".
const SPEAKS_AS_WE = /\b(we|we're|we'll|we've|we'd|our|ours|ourselves)\b|\bus\b/i;
const QUOTES_THE_PERSON = /^(walkthrough\.people\.relation\.|fact\.says\.lowercase_words$)/;

test("the check for an entry that speaks as 'we' finds what it should and lets look-alikes through", () => {
  for (const said of ["We copy it every day.", "You've added everyone we found.", "Ask us.", "Our service."]) expect(SPEAKS_AS_WE.test(said), said).toBe(true);
  for (const said of ["AI spending limit (US dollars)", "Prices are in US dollars.", "Your work is still there."]) {
    expect(SPEAKS_AS_WE.test(said.replace(/\bUS dollars\b/g, "dollars")), said).toBe(false);
  }
});

test("no entry speaks as 'we', 'us' or 'our', except the ones that quote the person's own phrases", () => {
  const said = Object.entries(words)
    .filter(([key]) => !QUOTES_THE_PERSON.test(key))
    .filter(([, text]) => SPEAKS_AS_WE.test(text.replace(/\bUS dollars\b/g, "dollars")));
  expect(said.map(([key, text]) => `${key}: ${text}`)).toEqual([]);
});

// The product's name comes from one entry, `app.name`; nothing else on screen names it by its earlier name.
test("the product's name is one entry, and no entry still uses its earlier name", () => {
  expect(words["app.name"]).toBe("Thimbleby");
  const earlier = Object.entries(words).filter(([, text]) => /\bPM Cockpit\b/.test(text));
  expect(earlier.map(([key]) => key)).toEqual([]);
});

// A person whose workspace holds only their own life is shown the `.just_me` variant of an entry (X44). A variant stands in for
// an entry that is there, keeps its placeholders, and says nothing of work: no job, business, project, team or meeting.
describe("the variants for a person with only their own life", () => {
  const variants = Object.entries(words).filter(([key]) => key.endsWith(".just_me"));
  const holes = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

  test("each stands in for an entry of the sheet and uses no placeholder the entry lacks", () => {
    expect(variants.length).toBeGreaterThan(20);
    expect(variants.filter(([key]) => !(key.slice(0, -".just_me".length) in words)).map(([key]) => key)).toEqual([]);
    expect(
      variants
        .filter(([key, text]) => !holes(text).every((hole) => holes(words[key.slice(0, -".just_me".length)] ?? "").includes(hole)))
        .map(([key]) => key),
    ).toEqual([]);
  });

  test("none speaks of work, a job, a business, a project, a team, a contract or a meeting", () => {
    const work = /\b(work|works|working|job|jobs|business|businesses|project|projects|team|teams|contract|contracts|meeting|meetings|employer|colleague|colleagues)\b/i;
    // The words that already named the person's own areas and stay: they say "area" for a project.
    expect(variants.filter(([, text]) => work.test(text)).map(([key, text]) => `${key}: ${text}`)).toEqual([]);
  });

  test("the entries the re-sweep named have one", () => {
    for (const key of [
      "stages.empty",
      "schedule.timeline.lane_other",
      "schedule.timeline.legend.off",
      "meeting.title",
      "handover.intro",
      "welcome.ai.tier.routine",
      "welcome.ai.tier.deep",
      "own_kinds.context",
      "search.label",
      "quality.counts.present",
    ]) {
      expect(`${key}.just_me` in words, key).toBe(true);
    }
  });
});

test("no entry of the sheet offers 'another command-line agent signed in as you', nor says a thing isn't built, available yet or only a stand-in", () => {
  const entries = Object.entries(words);
  const bad = entries.filter(([, text]) => /command-line agent signed in as you|isn't built|isn't available yet|not built yet|stand-in/i.test(String(text)));
  expect(bad.map(([key]) => key)).toEqual([]);
});

test("the Settings labels the review called internal read as what the person gets (S-1379)", () => {
  const words = sheet as Record<string, string>;
  const labels = [
    "settings.key.dispatch.knowledge.person_look_every_days",
    "settings.key.dispatch.knowledge.apply_guesses",
    "settings.key.steward.clashes.same_words_percent",
    "settings.key.steward.brief.enabled",
    "settings.key.ui.time_step",
    "settings.key.workspace.project.side_words.business",
    "settings.key.workspace.project.side_words.personal",
    "settings.business.words_named",
  ].map((k) => words[k]);
  expect(labels.every(Boolean)).toBe(true);
  for (const label of labels) expect(label).not.toMatch(/\b(days between looks|check new to-dos against|words that mean|title words in common|open today with the brief|a time box)\b/i);
  expect(words["settings.key.steward.clashes.same_words_percent"]).toMatch(/^Ask if two entries are one meeting/);
  expect(words["settings.key.steward.brief.enabled"]).toBe("Start Today with a summary");
});

test("the Settings and Add-ons labels say what the person gets, not the app's own words: workspace, input, catalog, reaches, Keep (S-1661)", () => {
  const words = sheet as Record<string, string>;
  const keys = [
    "settings.key.workspace.name",
    "settings.row.your_name.hint",
    "settings.key.workspace.plugins.catalog.enabled",
    "settings.key.workspace.plugins.catalog.shipped_feed",
    "settings.key.workspace.plugins.catalog.feeds",
    "settings.key.steward.conversation.record_chars",
    "backups.other.title",
    "addons.perm.reaches",
    "addons.catalog",
    "addons.catalog_add_title",
    "addons.catalog_address",
    "addons.feed.here",
  ];
  for (const key of keys) {
    expect(words[key], key).toBeTruthy();
    expect(words[key], key).not.toMatch(/\b(workspace|input|catalog|reaches|Keep|record)\b/);
  }
});

/** The words a call of `t` or `tn` can say and the values it gives them: the keys written in the call (each side of a condition), the
 * names it puts in, and none when the values are built somewhere else or spread in, where only the run can tell. */
function wordCalls(path: string, text: string): { at: string; keys: string[]; given: Set<string> }[] {
  const file = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, path.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const literals = (node: ts.Expression): string[] =>
    ts.isStringLiteralLike(node) ? [node.text] : ts.isConditionalExpression(node) ? [...literals(node.whenTrue), ...literals(node.whenFalse)] : ts.isParenthesizedExpression(node) ? literals(node.expression) : [];
  const calls: { at: string; keys: string[]; given: Set<string> }[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && (node.expression.text === "t" || node.expression.text === "tn") && node.arguments.length > 0) {
      const plural = node.expression.text === "tn";
      const keys = literals(node.arguments[0]).flatMap((key) => (plural ? [`${key}.one`, `${key}.other`, `${key}.zero`] : [key]));
      const vars = node.arguments[plural ? 2 : 1];
      const written = vars && ts.isObjectLiteralExpression(vars) ? vars : undefined;
      if (keys.length > 0 && (!vars || (written && !written.properties.some(ts.isSpreadAssignment)))) {
        const given = new Set((written?.properties ?? []).map((p) => (p.name && (ts.isIdentifier(p.name) || ts.isStringLiteralLike(p.name)) ? p.name.text : "")));
        if (plural) given.add("n");
        calls.push({ at: `${path.slice(root.length + 1)}:${file.getLineAndCharacterOfPosition(node.getStart()).line + 1}`, keys, given });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return calls;
}

/** What the page gives every entry by itself (`WordingProvider`'s base in main.tsx). */
const GIVEN_EVERYWHERE = ["assistant", "workspace"];

/** The calls that leave a placeholder of what they say without a value, which would then stand in the line as "{app}". */
const leftOut = (calls: { at: string; keys: string[]; given: Set<string> }[], entries: Record<string, string>) =>
  calls.flatMap(({ at, keys, given }) =>
    keys.flatMap((key) =>
      [key, `${key}.unnamed`, `${key}.just_me`].flatMap((entry) =>
        [...(entries[entry] ?? "").matchAll(/\{(\w+)\}/g)].map((m) => m[1]).filter((name) => !given.has(name) && !GIVEN_EVERYWHERE.includes(name)).map((name) => `${at} ${entry} {${name}}`),
      ),
    ),
  );

test("the check for a placeholder without a value finds one, in either side of a condition and in a plural, and lets a given one through (S-2123)", () => {
  const entries = { "a.b": "Open {app}", "a.c": "Open it", "a.d.one": "{n} of {total}", "a.d.other": "{n} of {total}", "a.e": "{assistant} did it" };
  const found = (text: string) => leftOut(wordCalls(join(root, "x.tsx"), text), entries);
  expect(found('t("a.b")')).toEqual(["x.tsx:1 a.b {app}"]);
  expect(found('t(on ? "a.b" : "a.c", { n: 1 })')).toEqual(["x.tsx:1 a.b {app}"]);
  expect(found('tn("a.d", 2)')).toEqual(["x.tsx:1 a.d.one {total}", "x.tsx:1 a.d.other {total}"]);
  expect(found('t("a.b", { app: name }); tn("a.d", 2, { total }); t("a.e"); t("a.b", vars); t("a.b", { ...vars })')).toEqual([]);
});

test("every call that says an entry gives it a value for each of its placeholders (S-2123)", () => {
  const calls = sources(root).flatMap((path) => wordCalls(path, readFileSync(path, "utf-8")));
  expect(calls.length).toBeGreaterThan(1000);
  expect(leftOut(calls, words)).toEqual([]);
});
