// A long list in pages (design 7.5): the edges, rows that leave, what starts the list again, groups, a link to one row, and the address.
import { act, render, renderHook, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, expect, test } from "vitest";
import { Paged } from "../ui/Pager";
import { forgetHeld, heldNow, useHeld } from "./address";
import { moved, trackPlace } from "./origin-place";
import { cut, cutGroups, LIST_ROWS, placesOf, usePages } from "./pages";
import { setSideChoice } from "./sides";
import { fromHash } from "./views";

const rows = (n: number, from = 1) => Array.from({ length: n }, (_, i) => `row-${from + i}`);
const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
const around = (rc?: { list_rows: number }) => {
  const c = client();
  if (rc) c.setQueryData(["runtime-config"], rc);
  return (props: { children: ReactNode }) => <QueryClientProvider client={c}>{props.children}</QueryClientProvider>;
};
const pagesOf = (first: Parameters<typeof usePages>[0], rc?: { list_rows: number }) =>
  renderHook((list: Parameters<typeof usePages>[0]) => usePages(list), { initialProps: first, wrapper: around(rc) });

beforeEach(() => {
  window.location.hash = "#work/open";
  forgetHeld();
  act(() => setSideChoice("all"));
});

test("a list that fits has one page; one row more makes two, and no page is ever empty", () => {
  const { result, rerender } = pagesOf({ keys: rows(LIST_ROWS) });
  expect([result.current.page, result.current.pages]).toEqual([1, 1]);
  rerender({ keys: rows(LIST_ROWS + 1) });
  expect(result.current.pages).toBe(2);
  act(() => result.current.go(2));
  expect(cut(rows(LIST_ROWS + 1), result.current)).toEqual(["row-26"]);
  rerender({ keys: [] });
  expect([result.current.page, result.current.pages]).toEqual([1, 1]);
});

test("the rows on a page are the setting's number", () => {
  const { result } = pagesOf({ keys: rows(30) }, { list_rows: 10 });
  expect([result.current.size, result.current.pages, result.current.to]).toEqual([10, 3, 10]);
});

test("when rows leave and the page is past the end the last page shows, and a row that comes back brings its page back", () => {
  const { result, rerender } = pagesOf({ keys: rows(51) });
  act(() => result.current.go(3));
  expect(cut(rows(51), result.current)).toEqual(["row-51"]);
  rerender({ keys: rows(50) });
  expect([result.current.page, result.current.pages]).toEqual([2, 2]);
  expect(cut(rows(50), result.current)).toHaveLength(25);
  rerender({ keys: rows(51) });
  expect(result.current.page).toBe(3);
});

test("the page is in the address, so a reload opens it; a page nobody has, or one that is no number, opens one that exists", () => {
  const first = pagesOf({ keys: rows(60) });
  act(() => first.result.current.go(2));
  expect(window.location.hash).toBe("#work/open?page=2");
  expect(fromHash(window.location.hash)).toBe("work/open");
  first.unmount();
  expect(pagesOf({ keys: rows(60) }).result.current.page).toBe(2);
  window.history.replaceState(null, "", "#work/since?page=99");
  expect(pagesOf({ keys: rows(60) }).result.current.page).toBe(3);
  window.history.replaceState(null, "", "#work/changed?page=two");
  expect(pagesOf({ keys: rows(60) }).result.current.page).toBe(1);
});

test("the page is kept while the list is still being read, and a list read again leaves it", () => {
  window.history.replaceState(null, "", "#records/notes?page=2");
  const { result, rerender } = pagesOf({ keys: [], waiting: true });
  expect(result.current.page).toBe(2);
  rerender({ keys: rows(60) });
  expect(result.current.page).toBe(2);
});

test("another filter, tab, search or order starts at the first page, and so does another side", () => {
  const { result, rerender } = pagesOf({ keys: rows(60), reset: "all" });
  act(() => result.current.go(3));
  rerender({ keys: rows(60), reset: "overdue" });
  expect(result.current.page).toBe(1);
  expect(heldNow()).toBe("");
  act(() => result.current.go(2));
  act(() => setSideChoice("work"));
  expect(result.current.page).toBe(1);
});

test("two lists on one screen each keep a page of their own, beside the filters the screen holds", () => {
  const both = renderHook(
    () => ({ people: usePages({ keys: rows(60) }), teams: usePages({ keys: rows(60), name: "teams" }), filter: useHeld<string>("who", "") }),
    { wrapper: around() },
  );
  act(() => both.result.current.filter[1]("me"));
  act(() => both.result.current.teams.go(3));
  expect([both.result.current.people.page, both.result.current.teams.page]).toEqual([1, 3]);
  expect(window.location.hash).toBe("#work/open?who=me&teams=3");
});

test("a link to one row opens the page that holds it", () => {
  const { result } = pagesOf({ keys: rows(60) });
  let found = false;
  act(() => void (found = result.current.show("row-51")));
  expect([found, result.current.page, result.current.turned]).toEqual([true, 3, 0]);
  act(() => void (found = result.current.show("row-99")));
  expect([found, result.current.page]).toEqual([false, 3]);
});

test("a plain link to the screen showing leaves its page; another screen starts at its first; the way back opens the page left", async () => {
  const { result, unmount } = pagesOf({ keys: rows(60) });
  act(() => result.current.go(2));
  await act(async () => {
    window.location.hash = "#work/open";
    await new Promise((done) => setTimeout(done, 20));
  });
  expect(result.current.page).toBe(2);
  expect(window.location.hash).toBe("#work/open?page=2");
  // A row opens its page, and the page's own way back names the list alone.
  const stop = trackPlace(() => "work/open");
  render(<button>Row 30</button>);
  screen.getByRole("button", { name: "Row 30" }).click();
  stop();
  unmount();
  window.location.hash = "#records/action/a-30";
  moved("work/open", "records/action/a-30");
  expect(pagesOf({ keys: rows(60) }).result.current.page).toBe(1);
  window.location.hash = "#work/open";
  moved("records/action/a-30", "work/open");
  expect(pagesOf({ keys: rows(60) }).result.current.page).toBe(2);
});

test("pages run over the rows whatever group they are in, and a group that goes on stands again at the top of the next page", () => {
  const groups = [
    { id: "late", rows: rows(20) },
    { id: "today", rows: rows(20, 21) },
    { id: "none", rows: [] as string[] },
    { id: "later", rows: rows(5, 41) },
  ];
  const page = (from: number, to: number) => cutGroups(groups, { from, to }).map((g) => [g.id, g.rows.length, g.whole.rows.length]);
  expect(page(0, 25)).toEqual([["late", 20, 20], ["today", 5, 20]]);
  expect(page(25, 50)).toEqual([["today", 15, 20], ["none", 0, 0], ["later", 5, 5]]);
});

test("a folded group stays folded and takes only the place of its heading", () => {
  const groups = [
    { id: "big", rows: rows(100) },
    { id: "small", rows: rows(30, 101) },
  ];
  const folded = (g: { id: string }) => g.id === "big";
  expect(groups.reduce((n, g) => n + placesOf(g, folded), 0)).toBe(31);
  expect(cutGroups(groups, { from: 0, to: 25 }, folded).map((g) => [g.id, g.rows.length])).toEqual([["big", 0], ["small", 24]]);
  expect(cutGroups(groups, { from: 25, to: 50 }, folded).map((g) => [g.id, g.rows.length])).toEqual([["small", 6]]);
});

function List(props: { n: number; waiting?: boolean }) {
  const all = rows(props.n);
  const pages = usePages({ keys: all, waiting: props.waiting });
  return (
    <Paged by={pages} label="To-dos">
      <ul>
        {cut(all, pages).map((row) => (
          <li key={row} data-row="" tabIndex={-1}>
            {row}
          </li>
        ))}
      </ul>
    </Paged>
  );
}

test("the foot says the page, turns it both ways, and puts the cursor on the first row; the ends keep their place", async () => {
  const user = userEvent.setup();
  const shown = render(<List n={60} />, { wrapper: around() });
  const foot = screen.getByRole("navigation", { name: "Pages of To-dos" });
  const [previous, next] = [screen.getByRole("button", { name: "Previous page" }), screen.getByRole("button", { name: "Next page" })];
  expect(foot).toHaveTextContent("Page 1 of 3");
  expect(previous).toBeDisabled();
  await user.click(next);
  expect(screen.getByRole("status")).toHaveTextContent("Page 2 of 3");
  expect(screen.getByText("row-26")).toHaveFocus();
  await user.click(next);
  expect(next).toBeDisabled();
  expect(previous).toBeInTheDocument();
  await user.click(previous);
  expect(screen.getByText("row-26")).toHaveFocus();
  shown.rerender(<List n={25} />);
  expect(screen.queryByRole("navigation")).toBeNull();
  expect(screen.getAllByRole("listitem")).toHaveLength(25);
});

test("the cursor is left alone as a list opens, and waits for the rows of a page that is still being read", async () => {
  const user = userEvent.setup();
  const shown = render(<List n={60} waiting />, { wrapper: around() });
  expect(document.body).toHaveFocus();
  await user.click(screen.getByRole("button", { name: "Next page" }));
  expect(screen.getByText("row-26")).not.toHaveFocus();
  shown.rerender(<List n={60} />);
  expect(screen.getByText("row-26")).toHaveFocus();
});
