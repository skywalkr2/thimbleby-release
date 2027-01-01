import "@testing-library/jest-dom/vitest";
import { screen } from "@testing-library/react";
import { fakeApi, renderApp, setupStep, setupView } from "../test-utils";
import { OptionalExtras } from "./OptionalExtras";

// What setup offered beside its counted steps has its place in Settings once setup is finished (S-3251): a mail add-on's own step too.
test("a mail add-on's own step is here as well as a first note and a template, and a sign-in, which Connections has, is not", async () => {
  fakeApi({
    "GET setup": () =>
      setupView([
        setupStep("workspace", { done: true }),
        setupStep("first_note"),
        setupStep("post/filing", { group: "mail", plugin: "post", label: "Choose where receipts go" }),
        setupStep("post/account", { group: "mail", plugin: "post", sign_in: "post/account", label: "Sign in to your post" }),
      ]),
  });
  const none = () => undefined;
  renderApp(<OptionalExtras onOpenPeople={none} onOpenAddons={none} onHandIn={none} onChooseSource={none} />);
  expect(await screen.findByText("Choose where receipts go")).toBeInTheDocument();
  expect(screen.queryByText("Sign in to your post")).toBeNull();
});
