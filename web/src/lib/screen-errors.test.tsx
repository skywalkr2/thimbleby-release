import { screen, waitFor } from "@testing-library/react";
import { ApiError } from "./api";
import { forgetScreenErrors, installScreenErrors, reportScreenError } from "./screen-errors";
import { PartBoundary, ScreenBoundary } from "../ui/PartBoundary";
import { fakeApi, renderApp } from "../test-utils";

// An error in the screens reaches the app's log (S-1846): its kind and its places in the built files, never its message, and once however
// often it comes back.

const SECRET = "Robin Sample's draft, card marked private";
/** The same kind of address on another host, as a browser extension's or another page's script has. */
const elsewhere = Object.assign(new URL("assets/theirs.js", document.baseURI), { hostname: "other.example" }).href;
const at = (file: string, line: number, column = 7) => `${new URL("assets/", document.baseURI).href}${file}:${line}:${column}`;

/** An error as Chrome writes one down: its message at the head of the stack, a place in an extension among the app's own. */
function thrown(message = SECRET, line = 12): Error {
  const error = new TypeError(message);
  error.stack = `TypeError: ${message}\n    at Yt (${at("Schedule-Ab1.js", line)})\n    at x (${elsewhere}:1:1)\n    at Object.<anonymous> (${at("index-9f.js", 1)})`;
  return error;
}

function Throws(props: { error: unknown }): never {
  throw props.error;
}

let calls: ReturnType<typeof fakeApi>;
const said = () => calls.filter((c) => c.route === "POST screen-errors").map((c) => c.body);
const PLACES = [
  { file: "Schedule-Ab1.js", line: 12, column: 7 },
  { file: "index-9f.js", line: 1, column: 7 },
];

beforeEach(() => {
  forgetScreenErrors();
  calls = fakeApi({ "POST screen-errors": () => ({ ok: "noted" }) });
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});
afterEach(() => vi.restoreAllMocks());

test("a part and a screen that couldn't be drawn say the error's kind and place, never its words", async () => {
  renderApp(
    <PartBoundary>
      <Throws error={thrown()} />
    </PartBoundary>,
  );
  await screen.findByRole("alert");
  await waitFor(() => expect(said()).toEqual([{ way: "part", kind: "TypeError", code: null, places: PLACES }]));
  renderApp(
    <ScreenBoundary>
      <Throws error={thrown(SECRET, 40)} />
    </ScreenBoundary>,
  );
  await waitFor(() => expect(said()).toHaveLength(2));
  expect(said()[1]).toMatchObject({ way: "screen", places: [{ line: 40 }, { line: 1 }] });
  expect(JSON.stringify(said())).not.toMatch(/Robin|draft|private|other\.example|theirs/);
});

test("Safari's stack is read too, a message that quotes a place is not, and the drawing library's error keeps its number alone", async () => {
  const error = new Error(`Minified React error #31; args: ${SECRET} ${at("Robin.js", 1)}`);
  error.stack = `Yt@${at("Schedule-Ab1.js", 12)}\n@${at("index-9f.js", 1)}`;
  reportScreenError("page", error);
  const chrome = thrown(`${SECRET}\n  ${at("Robin.js", 1)}`);
  reportScreenError("page", chrome);
  await waitFor(() => expect(said()).toHaveLength(2));
  expect(said()).toEqual([
    { way: "page", kind: "Error", code: 31, places: PLACES },
    { way: "page", kind: "TypeError", code: null, places: PLACES },
  ]);
});

test("a kind the app doesn't know, and a value that is no error, are 'other' with none of their words", async () => {
  const named = thrown();
  named.name = SECRET;
  reportScreenError("page", named);
  reportScreenError("promise", { note: SECRET });
  await waitFor(() => expect(said()).toHaveLength(2));
  expect(said()).toEqual([
    { way: "page", kind: "other", code: null, places: PLACES },
    { way: "promise", kind: "other", code: null, places: [] },
  ]);
});

test("a screen that fails in a loop sends one line, and a page never more than ten", async () => {
  for (let n = 0; n < 30; n += 1) reportScreenError("screen", thrown());
  await waitFor(() => expect(said()).toHaveLength(1));
  for (let n = 0; n < 30; n += 1) reportScreenError("screen", thrown(SECRET, 100 + n));
  await waitFor(() => expect(said()).toHaveLength(10));
});

test("what nothing caught is sent, a refused request and a notice with no error are not", async () => {
  const stop = installScreenErrors();
  const rejected = (reason: unknown) => window.dispatchEvent(Object.assign(new Event("unhandledrejection"), { reason }));
  window.dispatchEvent(new ErrorEvent("error", { message: SECRET }));
  rejected(new ApiError(409, SECRET));
  rejected(new DOMException("stopped", "AbortError"));
  window.dispatchEvent(new ErrorEvent("error", { message: SECRET, error: thrown() }));
  rejected(thrown(SECRET, 50));
  await waitFor(() => expect(said()).toHaveLength(2));
  expect(said().map((s) => (s as { way: string }).way)).toEqual(["page", "promise"]);
  stop();
});

test("a log that can't be reached makes no error of its own", async () => {
  calls = fakeApi({});
  const failed = vi.fn();
  window.addEventListener("unhandledrejection", failed);
  reportScreenError("page", thrown());
  await new Promise((done) => setTimeout(done, 20));
  expect(failed).not.toHaveBeenCalled();
  window.removeEventListener("unhandledrejection", failed);
});
