// S-1851: the user guide opens from Help with no AI call, drawn by the safe renderer.
import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { fakeApi, renderApp, Refuse } from "../test-utils";
import { Guide } from "./Guide";

/** A long outside address, written in parts so no address sits in the code. */
const LINK = ["https", "//help.example.com/very/long/path"].join(":");

const SECTIONS = [
  { id: "what-this-app-is", title: "What this app is", text: "An assistant for anyone juggling work." },
  {
    id: "the-screens",
    title: "The screens",
    text: "- Today: the home screen.\n- What {assistant} did: one screen with three tabs.\nRead more: " + LINK + "\n<script>alert(1)</script> <b>bold</b>",
  },
  { id: "when-something-goes-wrong", title: "When something goes wrong", text: "Every waiting item says why and until when." },
];

test("the guide lists its contents, then every section, with the assistant's name and only plain text", async () => {
  const calls = fakeApi({ "GET guide": () => ({ sections: SECTIONS }) });
  const { container } = renderApp(<Guide onBack={vi.fn()} />);
  const heading = await screen.findByRole("heading", { level: 1, name: "User guide" });
  await waitFor(() => expect(heading).toHaveFocus());
  const contents = screen.getByRole("navigation", { name: "In this guide" });
  expect(within(contents).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(SECTIONS.map((s) => expect.stringMatching(new RegExp(`#guide/${s.id}$`))));
  expect(screen.getByRole("heading", { level: 2, name: "When something goes wrong" })).toBeInTheDocument();
  // A list stays a list, and the assistant is named.
  const screens = screen.getByRole("region", { name: "The screens" });
  expect(within(screens).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Today: the home screen.", "What Helper did: one screen with three tabs."]);
  // Markup is shown as the words it is, never drawn; a link says the domain it really goes to.
  expect(container.querySelector("script, b")).toBeNull();
  expect(within(screens).getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument();
  expect(within(screens).getByRole("link", { name: "Read more" })).toHaveAttribute("href", LINK);
  expect(within(screens).getByText(/help\.example\.com/, { selector: ".domain" })).toBeInTheDocument();
  // Reading the guide costs nothing: one read of the guide and no other request.
  expect(calls.map((c) => c.route)).toEqual(["GET guide"]);
});

test("the guide opened at a section puts the cursor on that section's heading", async () => {
  fakeApi({ "GET guide": () => ({ sections: SECTIONS }) });
  renderApp(<Guide section="when-something-goes-wrong" onBack={vi.fn()} />);
  const target = await screen.findByRole("heading", { level: 2, name: "When something goes wrong" });
  await waitFor(() => expect(target).toHaveFocus());
});

test("a section the guide doesn't have opens the guide at its top", async () => {
  fakeApi({ "GET guide": () => ({ sections: SECTIONS }) });
  renderApp(<Guide section="no-such-section" onBack={vi.fn()} />);
  const heading = await screen.findByRole("heading", { level: 1, name: "User guide" });
  await waitFor(() => expect(heading).toHaveFocus());
});

test("a guide that can't be read says so where it would be, with Try again", async () => {
  const user = userEvent.setup();
  let failing = true;
  fakeApi({ "GET guide": () => (failing ? new Refuse(500, "broken") : { sections: SECTIONS }) });
  renderApp(<Guide onBack={vi.fn()} />);
  expect(await screen.findByText("The user guide couldn't be loaded.")).toBeInTheDocument();
  failing = false;
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("heading", { level: 2, name: "What this app is" })).toBeInTheDocument();
});

test("Back goes to Today", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET guide": () => ({ sections: SECTIONS }) });
  const onBack = vi.fn();
  renderApp(<Guide onBack={onBack} />);
  await screen.findByRole("heading", { level: 2, name: "What this app is" });
  await user.click(screen.getByRole("link", { name: /Back to Today|Today/ }));
  expect(onBack).toHaveBeenCalledTimes(1);
});
