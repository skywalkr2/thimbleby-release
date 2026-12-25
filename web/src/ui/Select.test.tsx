import "@testing-library/jest-dom/vitest";
import { vi } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { renderApp } from "../test-utils";
import { FormField } from "./FormField";
import { LONG_LIST, Select } from "./Select";

function Pick(props: { onChange?: (v: string) => void; value?: string; many?: number; filter?: boolean }) {
  const [value, setValue] = useState(props.value ?? "b");
  const names = props.many ? Array.from({ length: props.many }, (_, i) => `Place ${String(i + 1).padStart(2, "0")}`) : ["Apple", "Banana", "Cherry", "Blueberry"];
  return (
    <FormField id="pick" label="Fruit">
      <Select
        id="pick"
        filter={props.filter}
        value={value}
        onChange={(e) => {
          setValue(e.target.value);
          props.onChange?.(e.target.value);
        }}
      >
        {props.many ? names.map((n) => <option key={n} value={n}>{n}</option>) : (
          <>
            <option value="a">Apple</option>
            <option value="b">Banana</option>
            <option value="c">Cherry</option>
            <option value="d" disabled>
              Date
            </option>
            <option value="e">Blueberry</option>
          </>
        )}
      </Select>
    </FormField>
  );
}

test("it is the app's own list: a button that shows the choice, with no native select behind it", () => {
  const { container } = renderApp(<Pick />);
  const box = screen.getByRole("combobox", { name: "Fruit" });
  expect(box.tagName).toBe("BUTTON");
  expect(box).toHaveTextContent("Banana");
  expect(box).toHaveValue("b");
  expect(box).toHaveAttribute("aria-haspopup", "listbox");
  expect(box).toHaveAttribute("aria-expanded", "false");
  expect(container.querySelector("select")).toBeNull();
  expect(document.querySelector("select")).toBeNull();
});

test("it opens with the arrows, moves with the arrows, Home and End, and Enter picks", async () => {
  const seen: string[] = [];
  const user = userEvent.setup();
  renderApp(<Pick onChange={(v) => seen.push(v)} />);
  const box = screen.getByRole("combobox", { name: "Fruit" });
  box.focus();
  await user.keyboard("{ArrowDown}");
  expect(box).toHaveAttribute("aria-expanded", "true");
  const list = screen.getByRole("listbox", { name: "Fruit" });
  expect(list).toHaveFocus();
  // The chosen one is where the cursor starts.
  expect(list).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { name: "Banana" }).id);
  await user.keyboard("{ArrowDown}");
  expect(list).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { name: "Cherry" }).id);
  // A choice that can't be made is skipped.
  await user.keyboard("{ArrowDown}");
  expect(list).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { name: "Blueberry" }).id);
  await user.keyboard("{Home}");
  expect(list).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { name: "Apple" }).id);
  await user.keyboard("{End}{Enter}");
  expect(seen).toEqual(["e"]);
  expect(screen.queryByRole("listbox")).toBeNull();
  expect(box).toHaveFocus();
  expect(box).toHaveTextContent("Blueberry");
});

test("typing letters jumps to the choice that starts with them, and Escape closes with the cursor back on the button", async () => {
  const seen: string[] = [];
  const user = userEvent.setup();
  renderApp(<Pick onChange={(v) => seen.push(v)} />);
  const box = screen.getByRole("combobox", { name: "Fruit" });
  await user.click(box);
  await user.keyboard("bl");
  expect(screen.getByRole("listbox")).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { name: "Blueberry" }).id);
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("listbox")).toBeNull();
  expect(box).toHaveFocus();
  expect(seen).toEqual([]);
  expect(box).toHaveTextContent("Banana");
  // Typing on the closed button opens the list at the match.
  box.focus();
  await user.keyboard("c");
  expect(screen.getByRole("listbox")).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { name: "Cherry" }).id);
});

function Cities(props: { onChange: (v: string) => void }) {
  const [value, setValue] = useState("lagos");
  const cities: Array<[string, string]> = [
    ["lagos", "Lagos (West Africa time)"],
    ["los", "Los Angeles (Pacific time)"],
    ["nairobi", "Nairobi (East Africa time)"],
    ["new", "New York (Eastern time)"],
    ["oral", "Oral (West Kazakhstan time)"],
    ["paris", "Paris (Central European time)"],
    ["araguaina", "Araguaina (Brasilia time)"],
  ];
  return (
    <FormField id="zone" label="Zone">
      <Select
        id="zone"
        value={value}
        filter={false}
        onChange={(e) => {
          setValue(e.target.value);
          props.onChange(e.target.value);
        }}
      >
        {cities.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </Select>
    </FormField>
  );
}

test("a name of two words typed on the open list or the closed button picks that choice: the space is typed, the first letter is kept, and a word inside matches (S-1797)", async () => {
  const seen: string[] = [];
  const user = userEvent.setup();
  renderApp(<Cities onChange={(v) => seen.push(v)} />);
  const box = screen.getByRole("combobox", { name: "Zone" });
  // The list open: the space between the words never picks.
  await user.click(box);
  await user.keyboard("los angeles{Enter}");
  expect(seen).toEqual(["los"]);
  await user.click(box);
  await user.keyboard("new york{Enter}");
  expect(seen).toEqual(["los", "new"]);
  // The list closed: the letter that opens it counts.
  box.focus();
  await user.keyboard("paris{Enter}");
  expect(seen).toEqual(["los", "new", "paris"]);
  // A word inside the name matches when no name starts so.
  box.focus();
  await user.keyboard("eastern{Enter}");
  expect(seen).toEqual(["los", "new", "paris", "new"]);
  // A space after a pause still picks the choice the cursor is on, as it does for any list.
  await user.click(box);
  await user.keyboard("{ArrowDown}");
  const later = Date.now() + 1_000;
  const clock = vi.spyOn(Date, "now").mockReturnValue(later);
  await user.keyboard(" ");
  clock.mockRestore();
  expect(seen).toEqual(["los", "new", "paris", "new", "oral"]);
});

const activeName = () => document.getElementById(screen.getByRole("listbox").getAttribute("aria-activedescendant") ?? "")?.textContent;

test("letters that match nothing put the cursor back on the choice the list has, the list says so, and Enter changes nothing, with the list open or closed (S-1966)", async () => {
  const seen: string[] = [];
  const user = userEvent.setup();
  renderApp(<Cities onChange={(v) => seen.push(v)} />);
  const box = screen.getByRole("combobox", { name: "Zone" });
  for (const start of ["open", "closed"]) {
    if (start === "open") await user.click(box);
    else box.focus();
    // "pari" is Paris on the way; the whole word is no choice, so the cursor does not stay there.
    await user.keyboard("pari");
    expect(activeName()).toMatch(/^Paris/);
    await user.keyboard("sh");
    expect(activeName()).toMatch(/^Lagos/);
    expect(screen.getByRole("status")).toHaveTextContent("Nothing in this list starts with “parish”, so nothing changed.");
    // Enter picks nothing and leaves the words on screen to be read; pressed again it keeps the choice there is.
    await user.keyboard("{Enter}");
    expect(screen.getByRole("status")).toHaveTextContent("“parish”");
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(box).toHaveTextContent("Lagos (West Africa time)");
  }
  expect(seen).toEqual([]);
  // The next letters start afresh after that Enter, and what was said goes once a choice is found or pointed at.
  await user.click(box);
  await user.keyboard("zz{Enter}oral");
  expect(screen.getByRole("status")).toBeEmptyDOMElement();
  await user.keyboard("{Enter}");
  expect(seen).toEqual(["oral"]);
  await user.click(box);
  await user.keyboard("zz{ArrowDown}");
  expect(screen.getByRole("status")).toBeEmptyDOMElement();
  await user.keyboard("{Enter}");
  expect(seen).toEqual(["oral", "paris"]);
});

test("letters inside a word match nothing: they never jump to a choice that has nothing to do with them (S-1966)", async () => {
  const seen: string[] = [];
  const user = userEvent.setup();
  renderApp(<Cities onChange={(v) => seen.push(v)} />);
  await user.click(screen.getByRole("combobox", { name: "Zone" }));
  await user.keyboard("robi{Enter}{Enter}");
  expect(seen).toEqual([]);
});

test("a choice is found by its other names, which are never shown, before a choice that only starts the same way (S-1966)", async () => {
  const user = userEvent.setup();
  renderApp(
    <Select aria-label="Zone" defaultValue="lagos">
      <option value="lagos">Lagos</option>
      <option value="ind">Indianapolis</option>
      <option value="kol" data-search="India|Mumbai|New Delhi">
        Kolkata
      </option>
      <option value="new">New York</option>
    </Select>,
  );
  const box = screen.getByRole("combobox", { name: "Zone" });
  const typedIs = async (typed: string, shown: string) => {
    await user.click(box);
    expect(screen.queryByText(/Mumbai/)).toBeNull();
    await user.keyboard(`${typed}{Enter}`);
    expect(box).toHaveTextContent(shown);
  };
  await typedIs("mum", "Kolkata");
  await typedIs("indiana", "Indianapolis");
  await typedIs("india", "Kolkata");
  await typedIs("new", "New York");
  await typedIs("new delhi", "Kolkata");
});

test("a click opens the list and picks; a second click on the button closes it; selectOptions drives it", async () => {
  const seen: string[] = [];
  const user = userEvent.setup();
  renderApp(<Pick onChange={(v) => seen.push(v)} />);
  const box = screen.getByRole("combobox", { name: "Fruit" });
  await user.click(box);
  expect(screen.getByRole("option", { name: "Banana" })).toHaveAttribute("aria-selected", "true");
  await user.click(screen.getByRole("option", { name: "Apple" }));
  expect(seen).toEqual(["a"]);
  await user.selectOptions(box, "Cherry");
  expect(seen).toEqual(["a", "c"]);
  expect(box).toHaveValue("c");
});

test("a list asked to have a filter box has one that narrows it and Enter picks the first match", async () => {
  const seen: string[] = [];
  const user = userEvent.setup();
  renderApp(<Pick many={LONG_LIST + 8} filter value="Place 01" onChange={(v) => seen.push(v)} />);
  await user.click(screen.getByRole("combobox", { name: "Fruit" }));
  const filter = screen.getByRole("combobox", { name: "Search this list" });
  expect(filter).toHaveFocus();
  await user.keyboard("place 1");
  const shown = screen.getAllByRole("option").map((o) => o.textContent?.trim());
  expect(shown.length).toBeGreaterThan(0);
  expect(shown.every((n) => n?.includes("1"))).toBe(true);
  expect(shown.length).toBeLessThan(LONG_LIST + 8);
  await user.keyboard("{ArrowDown}{Enter}");
  expect(seen.length).toBe(1);
  expect(seen[0]).toContain("1");
  await user.click(screen.getByRole("combobox", { name: "Fruit" }));
  await user.keyboard("zzz");
  expect(screen.getByRole("status")).toHaveTextContent("Nothing matches");
});

test("a list has no box to type in unless asked, however long it is, and typing letters jumps to a choice", async () => {
  const user = userEvent.setup();
  renderApp(<Pick many={LONG_LIST + 8} value="Place 01" />);
  await user.click(screen.getByRole("combobox", { name: "Fruit" }));
  await user.keyboard("place 1");
  expect(screen.queryByRole("combobox", { name: "Search this list" })).toBeNull();
  expect(document.querySelectorAll("[data-select-panel] input[type=text]")).toHaveLength(0);
  await user.keyboard("{Escape}");
});

test("a short list has no filter box", async () => {
  const user = userEvent.setup();
  renderApp(<Pick />);
  await user.click(screen.getByRole("combobox", { name: "Fruit" }));
  expect(screen.queryByRole("combobox", { name: "Search this list" })).toBeNull();
});

test("a disabled list does not open, and an unmatched value shows the first choice", async () => {
  const user = userEvent.setup();
  renderApp(
    <>
      <Select aria-label="Off" value="x" disabled>
        <option value="a">Alpha</option>
      </Select>
    </>,
  );
  const box = screen.getByRole("combobox", { name: "Off" });
  expect(box).toBeDisabled();
  expect(box).toHaveTextContent("Alpha");
  await user.click(box);
  expect(screen.queryByRole("listbox")).toBeNull();
});

test("the cursor going into the list is not the control losing it", async () => {
  const left: string[] = [];
  const user = userEvent.setup();
  renderApp(
    <Select aria-label="Who" value="a" onBlur={() => left.push("blur")} onChange={() => undefined}>
      <option value="a">Alpha</option>
      <option value="b">Beta</option>
    </Select>,
  );
  await user.click(screen.getByRole("combobox", { name: "Who" }));
  expect(left).toEqual([]);
  await user.keyboard("{Escape}");
  expect(left).toEqual([]);
  await user.tab();
  expect(left).toEqual(["blur"]);
});

test("the shown choice carries its whole text as a title, since a long one is cut with an ellipsis", () => {
  renderApp(<Pick />);
  const box = screen.getByRole("combobox", { name: "Fruit" });
  expect(box.querySelector("span[title]")).toHaveAttribute("title", "Banana");
});

test("a choice that opens a field of its own leaves the cursor in that field, not back on the button", async () => {
  const user = userEvent.setup();
  function Adds() {
    const [adding, setAdding] = useState(false);
    return (
      <FormField id="org" label="Organization">
        <Select id="org" value="" onChange={(e) => setAdding(e.target.value === "add")}>
          <option value="">Not set</option>
          <option value="add">Add one…</option>
        </Select>
        {adding && <input aria-label="Name of the new one" autoFocus />}
      </FormField>
    );
  }
  renderApp(<Adds />);
  await user.click(screen.getByRole("combobox", { name: "Organization" }));
  await user.click(screen.getByRole("option", { name: "Add one…" }));
  expect(await screen.findByRole("textbox", { name: "Name of the new one" })).toHaveFocus();
});
