import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { project, unfiledItem, unfiledView } from "../lib/records-fixtures";
import { fakeApi, renderApp, Refuse, type Routes } from "../test-utils";
import { NotOnASide } from "./NotOnASide";
import { Unfiled } from "./Unfiled";

// A to-do, a question or a fact on no side asks for it where it stands, and an answer in one place answers it in all of them.

const work = { business: true, name: null, personal: "PRJ-1", chosen: "both", sides: [{ project: "PRJ-2", kind: "business", name: "Hale Upholstery", organization: null, removable: true, filed: 0 }] };
const alone = { business: false, name: null, personal: "PRJ-1", chosen: "me", sides: [] };

function serve(items: S["UnfiledItem"][], extra: Routes = {}, setup: unknown = work) {
  let left = items;
  return fakeApi({
    "GET setup/business": () => setup,
    "GET projects": () => [project("PRJ-1", "Personal", { side: true }), project("PRJ-2", "Hale Upholstery", { side: true })],
    "GET unfiled": () => unfiledView(...left),
    "POST unfiled/file": () => {
      left = [];
      return { changeset: "CS-1" };
    },
    "POST changesets/CS-1/undo": () => {
      left = items;
      return { restored: ["ACT-1"], skipped: [] };
    },
    ...extra,
  } as Routes);
}

const loose = unfiledItem("action", "ACT-1", "Send Gideon the swatches", { version: 4 });

test.each(["action", "question", "fact"] as const)("a %s on no side says so and one press files it, once however fast it is pressed", async (kind) => {
  const user = userEvent.setup();
  const calls = serve([unfiledItem(kind, "X-1", "Send Gideon the swatches", { version: 4 })]);
  renderApp(<NotOnASide kind={kind} id="X-1" />);
  const ask = await screen.findByRole("group", { name: "Not on a side yet" });
  expect(ask).toHaveTextContent("Not on a side yet");
  await user.dblClick(within(ask).getByRole("button", { name: /Hale Upholstery/ }));
  await waitFor(() => expect(screen.queryByText("Not on a side yet")).toBeNull());
  const filed = calls.filter((c) => c.route === "POST unfiled/file");
  expect(filed).toHaveLength(1);
  expect(filed[0].body).toEqual({ project: "PRJ-2", items: [{ kind, id: "X-1", read_version: 4 }] });
});

test("answered on the to-do it is answered in the list on Projects too, and Undo asks again in both", async () => {
  const user = userEvent.setup();
  serve([loose]);
  renderApp(
    <>
      <section aria-label="the to-do">
        <NotOnASide kind="action" id="ACT-1" />
      </section>
      <section aria-label="projects">
        <Unfiled />
      </section>
    </>,
  );
  const todo = screen.getByRole("region", { name: "the to-do" });
  const projects = screen.getByRole("region", { name: "projects" });
  await within(projects).findByText("Send Gideon the swatches");
  await user.click(await within(todo).findByRole("button", { name: /^Put .*Personal|Personal/ }));
  await waitFor(() => expect(projects).toBeEmptyDOMElement());
  expect(todo).toBeEmptyDOMElement();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await within(todo).findByText("Not on a side yet");
  await within(projects).findByText("Send Gideon the swatches");
});

test("one that has its place, and one of a person with nothing but their own life, ask nothing", async () => {
  serve([loose]);
  const { unmount } = renderApp(<NotOnASide kind="action" id="ACT-2" />);
  await waitFor(() => expect(document.querySelector("[data-not-on-a-side]")).toBeNull());
  unmount();
  const calls = serve([loose], {}, alone);
  renderApp(<NotOnASide kind="action" id="ACT-1" />);
  await waitFor(() => expect(calls.some((c) => c.route === "GET unfiled")).toBe(true));
  expect(document.querySelector("[data-not-on-a-side]")).toBeNull();
});

test("when filing fails the question stays and the reason is said", async () => {
  const user = userEvent.setup();
  serve([loose], { "POST unfiled/file": () => new Refuse(409, "It was changed meanwhile.") });
  renderApp(<NotOnASide kind="action" id="ACT-1" />);
  await user.click(await screen.findByRole("button", { name: /Hale Upholstery/ }));
  expect(await screen.findByText(/It was changed meanwhile\./)).toBeInTheDocument();
  expect(screen.getByText("Not on a side yet")).toBeInTheDocument();
});
