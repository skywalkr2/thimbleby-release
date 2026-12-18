import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { fakeApi, renderApp } from "../test-utils";
import { LearningNotice } from "./LearningNotice";

beforeEach(() => window.localStorage.clear());

test("once older mail is all found, the notice says how many messages are read of how many", async () => {
  fakeApi({ "GET today/learning": () => ({ active: true, state: "reading", read: 2, of: 5 }) });
  renderApp(<LearningNotice />);
  const notice = await screen.findByRole("status");
  expect(notice).toHaveTextContent("Thimbleby is still learning from your older mail.");
  expect(notice).toHaveTextContent("Reading older mail: 2 of 5 messages.");
});

test("while older mail is still being found it says how many are read so far and that the total isn't known, never a fraction", async () => {
  fakeApi({ "GET today/learning": () => ({ active: true, state: "finding", read: 4, of: 0 }) });
  renderApp(<LearningNotice />);
  const notice = await screen.findByRole("status");
  expect(notice).toHaveTextContent("Still finding older mail. 4 messages read so far; the total isn't known yet.");
  expect(notice).not.toHaveTextContent(/ of /);
});

test("while older mail is held it stays, says why and that it isn't fully read, and says when it carries on", async () => {
  fakeApi({ "GET today/learning": () => ({ active: true, state: "held", read: 5, of: 8, reason: "limit", until: "2026-10-09T00:00:00Z" }) });
  renderApp(<LearningNotice />);
  const notice = await screen.findByRole("status");
  expect(notice).toHaveTextContent("Older mail is waiting because an AI spending limit is reached, so it isn't fully read.");
  expect(notice).toHaveTextContent("Next try");
  expect(notice).toHaveTextContent("5 messages read so far.");
});

test("when older mail is read for its scope the notice says so", async () => {
  fakeApi({ "GET today/learning": () => ({ active: true, state: "done", read: 8, of: 8 }) });
  renderApp(<LearningNotice />);
  expect(await screen.findByRole("status")).toHaveTextContent("Your older mail is read for the days you chose.");
});

test("when no older read is under way there is no notice", async () => {
  const calls = fakeApi({ "GET today/learning": () => ({ active: false, read: 0, of: 0 }) });
  renderApp(<LearningNotice />);
  await waitFor(() => expect(calls.length).toBeGreaterThan(0));
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.queryByRole("status")).toBeNull();
});

test("it can be hidden for the day and stays hidden when the page is opened again", async () => {
  fakeApi({ "GET today/learning": () => ({ active: true, state: "finding", read: 0, of: 0 }) });
  const first = renderApp(<LearningNotice />);
  await userEvent.click(await screen.findByRole("button", { name: "Hide for today" }));
  expect(screen.queryByRole("status")).toBeNull();
  first.unmount();
  renderApp(<LearningNotice />);
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.queryByRole("status")).toBeNull();
});

test("a hold on the service says what the account card says for it: why, and when it carries on", async () => {
  const until = new Date(Date.now() + 40_000).toISOString();
  fakeApi({ "GET today/learning": () => ({ active: true, state: "held", read: 40, of: 0, reason: "carry_on", why: "throttled", until }) });
  renderApp(<LearningNotice />);
  expect(await screen.findByRole("status")).toHaveTextContent("The mail service asked to slow down, so the older mail isn't fully read. Next try in about a minute.");
});
