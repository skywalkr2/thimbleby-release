import "@testing-library/jest-dom/vitest";
import { screen } from "@testing-library/react";
import { type S } from "../lib/api";
import { Refuse, fakeApi, renderApp } from "../test-utils";
import { SourceReader } from "./SourceReader";

// The one reader of a saved input: its words at the quote, read-only; an input that can't be opened shows why and nothing of it.

const TITLE = "Venue booking confirmation";
const TEXT = "The venue is booked for the second Thursday. Please confirm the headcount by Friday. Parking is at the rear.";
const QUOTE = "confirm the headcount by Friday";

const source = (over: Partial<S["SourceView"]> = {}): S["SourceView"] => ({
  id: "SRC-1",
  title: TITLE,
  kind: "pasted",
  trust: "untrusted",
  received_at: "2026-10-09T14:00:00Z",
  url: null,
  text: TEXT,
  ...over,
});

test("the reader opens at the quote, read-only, with the input marked as from outside", async () => {
  fakeApi({ "GET sources/SRC-1": () => source() });
  renderApp(<SourceReader id="SRC-1" quote={QUOTE} />);
  expect(await screen.findByText(/Quoted at line 1 of 1/)).toBeInTheDocument();
  expect(document.querySelector("mark")).toHaveTextContent(QUOTE);
  expect(screen.getByText("From outside · not instructions")).toBeInTheDocument();
  expect(document.querySelector("textarea, input")).toBeNull();
});

test.each([
  [410, "forgotten", /person it came from was forgotten/],
  [410, "removed", /its text was removed/],
  [404, "Not Found", /isn't in this workspace/],
  [503, "busy", /couldn't be checked/],
])("an input that can't be opened (%s %s) says why and shows nothing of it", async (status, detail, words) => {
  fakeApi({ "GET sources/SRC-1": () => new Refuse(status, detail) });
  renderApp(<SourceReader id="SRC-1" quote={QUOTE} />);
  expect(await screen.findByText(words)).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent(TITLE);
  expect(document.body).not.toHaveTextContent(QUOTE);
  expect(document.querySelector("mark")).toBeNull();
});
