import { screen } from "@testing-library/react";
import { setSideChoice } from "../lib/sides";
import { fakeApi, renderApp } from "../test-utils";
import { WhatWasDone } from "./WhatWasDone";

afterEach(() => setSideChoice("all"));

test("Today leads to what the assistant did, with how many since the person last looked", async () => {
  fakeApi({ "GET handled/work/new": () => ({ new: 4 }) });
  renderApp(<WhatWasDone />);
  const link = await screen.findByRole("link", { name: "What Helper did (4 new)" });
  expect(link.getAttribute("href")).toMatch(/work\/handled$/);
});

test("with nothing new the way there stays, with no number", async () => {
  fakeApi({ "GET handled/work/new": () => ({ new: 0 }) });
  renderApp(<WhatWasDone />);
  expect(await screen.findByRole("link", { name: "What Helper did" })).toBeInTheDocument();
});

test("the number follows the side the person chose", async () => {
  setSideChoice("PRJ-shop");
  fakeApi({
    "GET setup/business": () => ({ business: true, name: "Example Works", personal: "PRJ-personal", sides: [{ project: "PRJ-shop", kind: "business", name: "Example Works" }] }),
    "GET projects": () => [],
    "GET views": () => [],
    "GET handled/work/new?side=PRJ-shop": () => ({ new: 2 }),
  });
  renderApp(<WhatWasDone />);
  expect(await screen.findByRole("link", { name: "What Helper did (2 new)" })).toBeInTheDocument();
});
