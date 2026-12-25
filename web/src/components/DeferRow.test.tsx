import { cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { setClockZone } from "../lib/dates";
import { renderApp } from "../test-utils";
import { useDefer } from "./DeferRow";

// The earliest day a put-off offers is the person's tomorrow, on the clock they set, not the computer's.

function Probe() {
  const { entry, form } = useDefer({ kind: "action", id: "A-1" }, []);
  return (
    <div>
      <button onClick={entry.run}>open</button>
      {form}
    </div>
  );
}

afterEach(() => {
  vi.useRealTimers();
  setClockZone(undefined);
  cleanup();
});

/** Whether the date box takes a day as its own choice, with the clock at an instant and the person's zone set. */
async function takes(instant: string, zone: string, typed: string): Promise<boolean> {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(instant));
  setClockZone(zone);
  const user = userEvent.setup({ advanceTimers: () => {} });
  renderApp(<Probe />);
  await user.click(screen.getByRole("button", { name: "open" }));
  const box = screen.getByRole("textbox", { name: "Follow up on" }) as HTMLInputElement;
  await user.type(box, typed);
  await user.tab();
  return box.validity.valid;
}

test("a person ahead of the computer's day is offered their own tomorrow, not a day the server refuses", async () => {
  // 23:30 UTC on the 22nd is already the 23rd at the far east of the world: their tomorrow is the 24th.
  expect(await takes("2026-10-22T23:30:00Z", "Pacific/Kiritimati", "2026-10-23")).toBe(false);
  cleanup();
  expect(await takes("2026-10-22T23:30:00Z", "Pacific/Kiritimati", "2026-10-24")).toBe(true);
});

test("a person behind the computer's day is not skipped past their real tomorrow", async () => {
  // 05:00 UTC on the 23rd is still the evening of the 22nd far to the west: their tomorrow is the 23rd.
  expect(await takes("2026-10-23T05:00:00Z", "Pacific/Pago_Pago", "2026-10-23")).toBe(true);
});
