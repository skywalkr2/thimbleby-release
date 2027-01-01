import { setClockZone } from "./dates";
import { heldAnswers, heldEffect, heldItem, heldMeta, heldTitle, titleWords } from "./queue-words";
import sheet from "../wording/en.json";

// The times in these made-up answers are UTC's, and are read here on a person's clock that is UTC's too, whatever zone the computer
// running the tests is in.
beforeEach(() => setClockZone("UTC"));
afterEach(() => setClockZone(null));

// A title is "{kind} from {person} · {topic}" (design 7.14): with no topic it says so, and work the app started says what
// the work was, never a cut-off sentence and never just "Work <assistant> started".

const words = sheet as Record<string, string>;
const t = (key: string, vars: Record<string, string | number> = {}) =>
  (words[key] ?? key).replace(/\{(\w+)\}/g, (_, name: string) => String(name === "assistant" ? "Helper" : (vars[name] ?? "")));
const has = (key: string) => key in words;
const base = { person: null, person_name: null, sender: null, topic: "" } as const;
const tn = (key: string, n: number, vars: Record<string, string | number> = {}) => t(`${key}.${n === 1 ? "one" : "other"}`, { ...vars, n });

test("mail the person sent is titled by who it went to (S-2825)", () => {
  expect(titleWords({ ...base, kind: "email_sent", person_name: "Pat Example", topic: "Reading venue" }, t, has)).toBe("Email you sent to Pat Example · Reading venue");
  expect(titleWords({ ...base, kind: "email_sent", sender: "Wren Aldous", others: 2 }, t, has)).toBe("Email you sent to Wren Aldous and 2 more");
  expect(titleWords({ ...base, kind: "email_sent" }, t, has)).toBe("Email you sent");
});

test("a title with a topic reads 'kind from person · topic'", () => {
  expect(titleWords({ ...base, kind: "email", person_name: "Pat Example", topic: "Reading venue" }, t, has)).toBe("Email from Pat Example · Reading venue");
});

test("a title with no topic says the topic is missing instead of using a piece of the input's first sentence", () => {
  expect(titleWords({ ...base, kind: "email", person_name: "Pat Example" }, t, has)).toBe("Email from Pat Example");
  expect(titleWords({ ...base, kind: "pasted" }, t, has)).toBe("Your pasted notes");
});

test("work the app started is named by its kind of task and what it is about", () => {
  expect(titleWords({ ...base, kind: "task", task: "notes", subject: "Launch reading" }, t, has)).toBe("Filing notes · Launch reading");
});

test("a change the app made by itself is titled by what it did", () => {
  expect(titleWords({ ...base, kind: "own", topic: "Settled what I had learned" }, t, has)).toBe("Settled what I had learned");
  expect(titleWords({ ...base, kind: "own" }, t, has)).toBe("Something Helper started");
});

test("the follow-on after a move is titled by what happened to the item, never by the name of the run", () => {
  const title = titleWords({ ...base, kind: "task", task: "follow-on", subject: "Print sync" }, t, has);
  expect(title).toBe("After 'Print sync' moved");
  expect(title).not.toMatch(/checking|follow-on/i);
  // With no subject there is nothing to say moved, so it falls back to the kind of work.
  expect(titleWords({ ...base, kind: "task", task: "follow-on" }, t, has)).toBe("Checking what a move changes");
});

test("a kind of task the sheet doesn't name reads as the assistant's work, with its subject", () => {
  expect(titleWords({ ...base, kind: "task", task: "some-plugin/draft", subject: "Chapter 3" }, t, has)).toBe("Helper's work · Chapter 3");
});

test("work with no known kind or subject still says whose work it is", () => {
  expect(titleWords({ ...base, kind: "task" }, t, has)).toBe("Something Helper started");
  expect(titleWords({ ...base, kind: "task", task: "notes" }, t, has)).toBe("Filing notes");
});

test("news of where a project stands is one question that says each change a yes makes (S-2835)", () => {
  const set = { ask: "step", item: "Lantern Walk", record: "PRJ-1", record_kind: "project", step: "set" } as const;
  const held = {
    ...set,
    step: "standing",
    field: "status",
    value: "At risk",
    from_value: "On track",
    comes_with: [{ ...set, field: "summary", value: "The first draft of the booklet is with the printer.", from_value: null }],
  } as const;
  expect(heldTitle(held as never, t)).toBe("Update 'Lantern Walk' with this news?");
  expect(heldAnswers(held as never, t)).toEqual({ primary: "Update it", other: "Leave it as it is" });
  expect(heldEffect(held as never, t, tn)).toBe(
    "The status of 'Lantern Walk' changes from On track to At risk. The summary of 'Lantern Walk' becomes “The first draft of the booklet is with the printer.”. It has none now.",
  );
});

test("news of a parcel on the schedule asks what would change, never to add it, and a yes says each change (S-2908)", () => {
  const about = { ask: "step", item: "Corner shop delivery", record: "EVT-1", record_kind: "event" } as const;
  const moved = { ...about, step: "event_move", value: "2026-12-28", from_value: "2026-12-29" };
  expect(heldTitle(moved as never, t)).toMatch(/^Move 'Corner shop delivery' to .*28\?$/);
  const held = { ...about, step: "delivery_tracking", value: "654321", from_value: "123456", comes_with: [moved, { ...about, step: "delivery_out" }] };
  expect(heldTitle(held as never, t)).toBe("Change the tracking number of 'Corner shop delivery' to the one ending in 654321?");
  expect(heldAnswers(held as never, t)).toEqual({ primary: "Change it", other: "Keep mine" });
  expect(heldEffect(held as never, t, tn)).toMatch(/^'Corner shop delivery' gets the tracking number ending in 654321 in place of the one ending in 123456\. .* moves from .*29 to .*28\. .* is out for delivery\.$/);
});

test("a number or a carrier the parcel has none of is said to be added, never changed (S-2974)", () => {
  const about = { ask: "step", item: "Corner shop delivery", record: "EVT-1", record_kind: "event" } as const;
  const held = { ...about, step: "delivery_out", comes_with: [{ ...about, step: "delivery_tracking", value: "654321" }, { ...about, step: "delivery_carrier", value: "Example Freight" }] };
  expect(heldEffect(held as never, t, tn)).toBe(
    "'Corner shop delivery' is out for delivery. 'Corner shop delivery' gets the tracking number ending in 654321. It has none now. 'Corner shop delivery' is carried by Example Freight. Nobody is named now.",
  );
  expect(heldTitle({ ...about, step: "delivery_tracking", value: "654321" } as never, t)).toBe("Give 'Corner shop delivery' the tracking number ending in 654321?");
});

test("a parcel with no day yet is asked about without naming one (S-2908)", () => {
  const held = { ask: "step", step: "event_add", item: "Corner shop delivery", value: null, from_value: null } as const;
  expect(heldTitle(held as never, t)).toBe("Add 'Corner shop delivery' to your calendar?");
  expect(heldEffect(held as never, t, tn)).toBe("'Corner shop delivery' is on your calendar in the app, with no day yet.");
});

test("a held guess at how long a to-do takes is a question with the length in words and answers that name it", () => {
  const held = { ask: "effort", item: "Write the report", value: "90", from_value: null } as const;
  expect(heldTitle(held, t)).toBe("Does 'Write the report' take about 1 hour 30 minutes?");
  expect(heldAnswers(held, t)).toEqual({ primary: "Yes, about 1 hour 30 minutes", other: "Leave it as it is" });
  expect(heldAnswers({ ...held, from_value: "45" }, t).other).toBe("Leave it at 45 minutes");
});

test("a held reminder for a dated item is a question naming the day, with answers that name the moment or no reminder", () => {
  const held = { ask: "remind", item: "The plan renews", value: "2026-12-01T09:00:00+00:00", from_value: null, day: "2026-12-15" } as const;
  expect(heldTitle(held, t)).toMatch(/^Remind you about 'The plan renews' before .*15\?$/);
  const answers = heldAnswers(held, t);
  expect(answers.primary).toMatch(/^Remind me .*9:00/);
  expect(answers.other).toBe("No reminder");
  expect(heldAnswers({ ...held, from_value: "2026-12-05T09:00:00+00:00" }, t).other).toMatch(/^Leave the reminder at .*9:00/);
});

test("a day the rules found in a message is asked as 'is this the right day', with plain answers and no internal word", () => {
  const held = { ask: "fact_date", item: "Your next payment is due 2026-12-01.", value: "2026-12-01", day: "renewal" } as const;
  const title = heldTitle(held, t);
  expect(title).toMatch(/^Is .*1.* the right day for the renewal: 'Your next payment is due .*\.'\?$/);
  expect(title).not.toMatch(/input/i);
  expect(heldAnswers(held, t)).toEqual({ primary: "Yes, that's the day", other: "No, it isn't" });
  expect(heldTitle({ ...held, day: "something" }, t)).toContain("the date:");
});

test("a day found in a message is asked about by what is due and to whom, never by a line of the invoice, when the message says so (S-2868)", () => {
  const line = "$21.20 USD due December 26, 2026";
  const held = { ask: "fact_date", item: line, value: "2026-12-26", day: "deadline", from_title: "Invoice for December", from_name: "Example Hosting", amount: "$21.20 USD" } as const;
  expect(heldTitle(held, t)).toBe("Is a payment of $21.20 USD to Example Hosting due on Sat, Dec 26?");
  expect(heldEffect(held, t, tn)).toBe("Sat, Dec 26 is kept as the day $21.20 USD is due to Example Hosting.");
  expect(heldTitle({ ...held, amount: null }, t)).toBe("Is Sat, Dec 26 the right day for the deadline Example Hosting wrote about in 'Invoice for December'?");
  expect(heldTitle({ ...held, from_name: null }, t)).toBe("Is Sat, Dec 26 the right day for the deadline in 'Invoice for December'?");
  for (const known of [held, { ...held, amount: null }, { ...held, from_name: null }]) expect(`${heldTitle(known, t)} ${heldEffect(known, t, tn)}`).not.toContain(line);
  // A message with no title and no sender on record is still asked about by its own words.
  expect(heldTitle({ ...held, from_name: null, from_title: null }, t)).toContain("$21.20 USD due");
});

test("a question about a warranty, an expiry or a renewal always says the year, and any other day says it when it is another year's (S-2456)", () => {
  const held = { ask: "fact_date", item: "Boiler warranty", value: "2029-06-01", day: "warranty" } as const;
  expect(heldTitle(held, t)).toBe("Is Fri, Jun 1, 2029 the right day for the warranty: 'Boiler warranty'?");
  for (const kind of ["warranty", "expiry", "renewal"]) expect(heldTitle({ ...held, value: "2026-12-01", day: kind }, t)).toContain("Tue, Dec 1, 2026");
  expect(heldTitle({ ...held, value: "2026-12-01", day: "bill" }, t)).toContain("Is Tue, Dec 1 the right day");
  const moved = { ask: "date", item: "File accounts", value: "2028-01-31", from_value: "2027-01-31" } as const;
  expect(heldTitle(moved, t)).toContain("Mon, Jan 31, 2028");
  expect(heldAnswers(moved, t).primary).toContain("Mon, Jan 31, 2028");
  expect(heldAnswers(moved, t).other).toContain("Sun, Jan 31, 2027");
});

test("a voice note waiting to be turned into text is titled by the file it is about", () => {
  expect(titleWords({ ...base, kind: "task", task: "transcribe", subject: "walk.m4a" }, t, has)).toBe("Turn the voice note 'walk.m4a' into text");
  expect(titleWords({ ...base, kind: "task", task: "transcribe" }, t, has)).toBe("Turning a voice note into text");
});

test("writing asked for on a to-do is titled by the to-do it is for, never as a bare note", () => {
  expect(titleWords({ ...base, kind: "task", task: "action-work", subject: "Pay the installment" }, t, has)).toBe("The writing for 'Pay the installment'");
});

// S-1008: a detail from mail about someone saved is its own question, naming the person, the value, the side and the words.
const ask = (fields: Record<string, unknown>) => ({ told: [], owners: [], ...fields }) as never;

test("a phone number from mail asks to add it to the person, says the value and the side, and shows the quoted words", () => {
  const held = ask({ ask: "contact", item: "Pat Lee", value: "555 0142", detail_kind: "phone", side_name: "Day Job", quote: "Pat, mobile 555 0142" });
  expect(heldTitle(held, t)).toBe("Add this phone to Pat Lee?");
  expect(heldEffect(held, t, tn)).toBe("555 0142 is saved as Pat Lee's phone on Day Job.");
  expect(heldMeta(held, t)).toContain("Pat, mobile 555 0142");
  expect(heldAnswers(held, t)).toEqual({ primary: "Add it", other: "Don't add it" });
});

test("a relation from mail asks to save it for the person, on its side", () => {
  const held = ask({ ask: "relation", item: "Pat Lee", value: "our bookkeeper", side_name: "Second Trade", quote: "Pat is our bookkeeper" });
  expect(heldTitle(held, t)).toBe("Save this relationship for Pat Lee?");
  expect(heldEffect(held, t, tn)).toBe("Pat Lee is saved as our bookkeeper on Second Trade.");
});

test("a sender for a friend saved with only a name asks 'Is this' them, shows the address and says what yes does", () => {
  const held = ask({ ask: "sender", item: "Pat Lee", value: "pat.lee@home.example.com", side_name: "Personal", quote: "From: Pat Lee <pat.lee@home.example.com>" });
  expect(heldTitle(held, t)).toBe("Is this Pat Lee?");
  expect(heldEffect(held, t, tn)).toBe("pat.lee@home.example.com is saved as Pat Lee's email on Personal, and this message is linked to them.");
  expect(heldAnswers(held, t).primary).toBe("Save email and link this message");
  // With one side only, the sentence names no side rather than an empty one.
  expect(heldEffect(ask({ ask: "sender", item: "Pat Lee", value: "pat@example.com" }), t, tn)).toBe("pat@example.com is saved as Pat Lee's email, and this message is linked to them.");
});

// S-1974: every other step that waits is asked as a question about its item, with what it has now and the new value.
const step = (fields: Record<string, unknown>) => ask({ ask: "step", item: "Book the hall", ...fields });
const STEP_VALUES = { value: "2026-11-06", from_value: "2026-11-05", to_name: "Robin Sample", until: "2026-11-09", field: "notes" };
/** The steps that are only ever about something there is now. */
const ALWAYS_FROM = new Set(["fact_replace", "list_rename", "list_merge"]);
const steps = [...new Set(Object.keys(words).map((key) => /^queue\.held\.q\.step\.(\w+)/.exec(key)?.[1]))].filter((s): s is string => !!s && s !== "set_long");

test.each(steps)("a step of the kind %s names its item in its question, and leaves no placeholder, no code and no empty name in any of its words", (kind) => {
  for (const values of [STEP_VALUES, { ...STEP_VALUES, from_value: null, to_name: null, until: null }]) {
    const held = step({ step: kind, ...values, ...(kind === "stance" ? { value: "watch" } : {}), ...(kind.startsWith("role_") || kind === "draft_to" ? { to_name: "Robin Sample" } : {}), ...(ALWAYS_FROM.has(kind) ? { from_value: "the old one" } : {}) });
    const { primary, other } = heldAnswers(held, t);
    const said = [heldTitle(held, t), primary, other, heldEffect(held, t, tn)];
    if (values.from_value) expect(said[0]).toContain("Book the hall");
    for (const words of said) {
      expect(words).not.toMatch(/queue\.held|\{|\}|''|“”| {2}|\d{4}-\d{2}-\d{2}/);
      expect(words.trim()).not.toBe("");
    }
    expect(primary).not.toBe(other);
  }
});

test("a new value for a field says what it is now and what it would be, and the two answers name the result", () => {
  const held = step({ step: "set", field: "priority", value: "high", from_value: "low" });
  expect(heldTitle(held, t)).toBe("Change the priority of 'Book the hall' to high?");
  expect(heldEffect(held, t, tn)).toBe("The priority of 'Book the hall' changes from low to high.");
  expect(heldAnswers(held, t)).toEqual({ primary: "Change it to high", other: "Leave it as it is" });
});

test("a lesson that would say something else is one question by its new words, whole, with the old ones and what it checks under it (S-3255)", () => {
  const words = "A card's automatic payment needs no to-do: put the day the money comes out on the calendar, and nothing before that day is known.";
  const held = step({ step: "relearn", item: words, from_value: "Make a to-do for it.", comes_with: [step({ step: "relearn_check", item: "Look for the day first.", from_value: "Look for a to-do." })] });
  expect(heldTitle(held, t)).toBe(`Use this from now on: '${words}'?`);
  expect(heldEffect(held, t, tn)).toBe("It takes the place of “Make a to-do for it.”. What is checked each time: “Look for the day first.” Before, it was “Look for a to-do.”");
  expect(heldAnswers(held, t)).toEqual({ primary: "Use the new one", other: "Keep the old one" });
});

test("a long value is shown whole where the question says what yes does, not in the question or on a button", () => {
  const long = "Call the hall first, then the caterer, and ask both about the side door.";
  const held = step({ step: "set", field: "notes", value: long, from_value: "Call first." });
  expect(heldTitle(held, t)).toBe("Change the notes of 'Book the hall'?");
  expect(heldAnswers(held, t).primary).toBe("Use the new one");
  expect(heldEffect(held, t, tn)).toContain(long);
  expect(heldEffect(held, t, tn)).toContain("Call first.");
});

test("a moved entry's answers are the new day and the day it has", () => {
  const { primary, other } = heldAnswers(step({ step: "event_move", ...STEP_VALUES }), t);
  expect(primary).toMatch(/^Move it to .*6$/);
  expect(other).toMatch(/^Leave it on .*5$/);
});

test("the item a question is about can be opened when it has a page, and a rule question offers its own change instead", () => {
  expect(heldItem(step({ step: "event_move", record: "EVT-1", record_kind: "event" }))).toEqual({ kind: "event", id: "EVT-1" });
  expect(heldItem(step({ step: "rule_retire", record: "RUL-1", record_kind: "rule" }))).toBeNull();
  expect(heldItem(step({ step: "note" }))).toBeNull();
});

test("a proposed project says which side it would go on, or that it would be on none; with one side it says neither (S-3237)", () => {
  const held = { ask: "step", step: "project_add", item: "Harvest Fair" } as const;
  expect(heldTitle({ ...held, side_name: "Work" } as never, t)).toBe("Add 'Harvest Fair' as a project on Work?");
  expect(heldEffect({ ...held, side_name: "Work" } as never, t, tn)).toBe("'Harvest Fair' is a project of yours on Work, and this work goes under it.");
  expect(heldTitle({ ...held, side_name: "" } as never, t)).toBe("Add 'Harvest Fair' as a project?");
  expect(heldEffect({ ...held, side_name: "" } as never, t, tn)).toMatch(/It is on none of your sides until you say which\.$/);
  expect(heldTitle(held as never, t)).toBe("Add 'Harvest Fair' as a project?");
  expect(heldEffect(held as never, t, tn)).toBe("'Harvest Fair' is a project of yours, and this work goes under it.");
});
