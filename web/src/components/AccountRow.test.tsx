import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import type { AccountState } from "../lib/connections";
import { fakeApi, renderApp } from "../test-utils";
import { AccountRow } from "./AccountRow";

const ADDRESS = "pat@example.com";

const account: AccountState = {
  key: ADDRESS,
  name: ADDRESS,
  connector: "demo/mail",
  sources: [{ id: "inbox", label: "Inbox", connector: "demo/mail", connector_label: "Mail", enabled: true, account: ADDRESS, account_state: "signed_in", read_at: null } as AccountState["sources"][number]],
  need: null,
  fare: "read",
  waiting: false,
  since: null,
  latest: null,
  tone: "ok",
};

function signIns(actingMissing: string[]): S["SignInView"][] {
  return [
    {
      name: "demo/service",
      label: "The service",
      status: "signed_in",
      ready: true,
      callback: "http://localhost:8080/auth/callback",
      app: "workspace",
      can_paste: false,
      needs_secret: false,
      set_aside: false,
      several: false,
      default_unusable: false,
      can_act: true,
      own_app_steps: [],
      accounts: [{ key: "k", address: ADDRESS, status: "signed_in", missing: [], acting: true, acting_missing: actingMissing }],
    },
  ];
}

beforeEach(() => {
  vi.stubGlobal("open", () => ({ closed: false, close: () => undefined, location: { href: "" } }));
});
afterEach(() => {
  vi.unstubAllGlobals();
});

test("an account whose service didn't grant what sending needs says so on its row, with the button that signs that account in again", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET sign-ins": () => signIns(["send"]),
    "POST sign-ins/demo/service/start": () => ({ url: "about:blank#signin" }),
  });
  renderApp(
    <ul>
      <AccountRow account={account} />
    </ul>,
  );
  const row = (await screen.findByText("Sending needs you to sign in again.")).closest("li") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: `Sign in again as ${ADDRESS}` }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST sign-ins/demo/service/start?account=pat%40example.com")).toBe(true));
});

test("an account with everything granted has no such line and no button", async () => {
  const calls = fakeApi({ "GET sign-ins": () => signIns([]) });
  renderApp(
    <ul>
      <AccountRow account={account} />
    </ul>,
  );
  await waitFor(() => expect(calls.some((c) => c.route === "GET sign-ins")).toBe(true));
  await screen.findByText(ADDRESS);
  expect(screen.queryByText("Sending needs you to sign in again.")).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
});

test("with two services in one add-on, the second's expired account opens the second sign-in, its address held at both (S-1430)", async () => {
  const user = userEvent.setup();
  const [first] = signIns([]);
  const expired = { key: "k", address: ADDRESS, status: "expired" as const, missing: [], acting: false, acting_missing: [] };
  const calls = fakeApi({
    "GET sign-ins": () => [first, { ...first, name: "demo/second", label: "The second service", status: "expired", accounts: [expired] }],
    "POST sign-ins/demo/service/start": () => ({ url: "about:blank#first" }),
    "POST sign-ins/demo/second/start": () => ({ url: "about:blank#second" }),
  });
  const part = (id: string, connector: string, signIn: string, state: string) => ({ ...account.sources[0], id, connector, sign_in: signIn, account_state: state }) as AccountState["sources"][number];
  renderApp(
    <ul>
      <AccountRow
        account={{ ...account, need: "again", tone: "danger", sources: [part("inbox", "demo/mail", "demo/service", "signed_in"), part("other", "demo/other", "demo/second", "expired")] }}
      />
    </ul>,
  );
  await user.click(await screen.findByRole("button", { name: `Sign in again as ${ADDRESS}` }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST sign-ins/demo/second/start?account=pat%40example.com")).toBe(true));
  expect(calls.some((c) => c.route.startsWith("POST sign-ins/demo/service/start"))).toBe(false);
});
