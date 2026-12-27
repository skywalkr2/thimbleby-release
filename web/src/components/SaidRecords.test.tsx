import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import { setSideChoice } from "../lib/sides";
import { fakeApi, renderApp } from "../test-utils";
import { SaidRecords } from "./SaidRecords";

afterEach(() => setSideChoice("all"));

const named = [{ words: "“Call the plumber”", kind: "action", id: "ACT-3", side: "PRJ-personal", instead: "a to-do on another side" }];
const routes = {
  "GET setup/business": () => ({ business: true, name: "Example Works", personal: "PRJ-personal", sides: [{ project: "PRJ-shop", kind: "business", name: "Example Works" }] }),
  "GET views": () => [],
};
const show = () => renderApp(<p data-testid="line"><SaidRecords text="Nothing was closed in “Call the plumber”. “Call the plumber” is still open." named={named} /></p>);

test("a record's title in the assistant's sentence opens the record, and the words read whole for a copy", async () => {
  fakeApi(routes);
  show();
  const links = await screen.findAllByRole("link", { name: "“Call the plumber”" });
  expect(links).toHaveLength(2);
  expect(links[0].getAttribute("href")).toMatch(/records\/action\/ACT-3$/);
  expect(screen.getByTestId("line")).toHaveTextContent("Nothing was closed in “Call the plumber”. “Call the plumber” is still open.");
});

test("a record on a side the screen isn't showing is said in plain words, with no way to it", async () => {
  fakeApi(routes);
  setSideChoice("PRJ-shop");
  show();
  await waitFor(() => expect(screen.getByTestId("line")).toHaveTextContent("Nothing was closed in a to-do on another side. a to-do on another side is still open."));
  expect(screen.queryByRole("link")).toBeNull();
});
