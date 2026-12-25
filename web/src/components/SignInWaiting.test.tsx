import "@testing-library/jest-dom/vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { accountStates } from "../lib/connections";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { AccountRow } from "./AccountRow";
import { AccountTodayRows } from "./AccountToday";

// An account that has to sign in again, from the header's popover and from Today: while the browser is waited for there is a way to
// stop, and a sign-in that could not start says why (S-1454).

const source = { id: "mail", label: "Mail", connector: "demo/mail", connector_label: "Demo mail", account: "alex@example.com", reads: ["mail"], enabled: true, need: "sign_in", health: { state: "signed_out" }, problem_kind: "auth", last_error: "signed out" } as unknown as S["WatchSourceView"];
const item = { name: "demo/account", label: "Demo", status: "expired", ready: true, accounts: [{ key: "a", address: "alex@example.com", status: "expired" }] } as unknown as S["SignInView"];

const again = () => accountStates([source]).map((a) => ({ ...a, need: "again" as const }));
type Accounts = ReturnType<typeof again>;

const PLACES = {
  "the header's popover": (accounts: Accounts) => <ul>{accounts.map((a) => <AccountRow key={a.key} account={a} />)}</ul>,
  Today: (accounts: Accounts) => <AccountTodayRows accounts={accounts} everySide={false} onOpenConnections={() => undefined} />,
};

beforeEach(() => vi.stubGlobal("pywebview", { api: { open_external: () => undefined } }));
afterEach(() => vi.unstubAllGlobals());

test.each(Object.entries(PLACES))("in %s a waiting sign-in has Cancel, and one that can't start says why", async (_name, ui) => {
  const user = userEvent.setup();
  let refuse = false;
  fakeApi({
    "GET sign-ins": () => [item],
    "GET watch": () => [source],
    "POST sign-ins/demo/account/start": () => (refuse ? new Refuse(409, "The service isn't answering.") : { url: "http://localhost:9090/login", ticket: "tk-1" }),
    "GET sign-ins/outcome/tk-1": () => ({ outcome: "waiting", name: "demo/account", error: "", detail: "" }),
  });
  renderApp(<>{ui(again())}</>);
  const button = await screen.findByRole("button", { name: /^Sign in again/ });
  await user.click(button);
  const waiting = await screen.findByRole("status");
  expect(waiting).toHaveTextContent("Waiting for you to sign in on the page that opened.");
  await user.click(within(waiting).getByRole("button", { name: /^Cancel signing in/ }));
  expect(button).toBeEnabled();
  refuse = true;
  await user.click(button);
  expect(await screen.findByRole("alert")).toHaveTextContent("The service isn't answering.");
});
