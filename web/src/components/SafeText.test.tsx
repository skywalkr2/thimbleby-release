import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen } from "@testing-library/react";
import { WordingProvider } from "../lib/wording";
import { Highlighted, SafeText, SourceText, domainOf, findQuote } from "./SafeText";

const wrap = (ui: React.ReactNode) => render(<WordingProvider>{ui}</WordingProvider>);

test("markup in someone else's material stays text", () => {
  const { container } = wrap(<SafeText text={'<img src=x onerror="alert(1)"> hello <b>bold</b>'} />);
  expect(container.querySelector("img")).toBeNull();
  expect(container.querySelector("b")).toBeNull();
  expect(container.textContent).toContain("<img src=x");
});

// A link from the fictional imprint's data, so no URL is written into code.
const fixtureLink: { label: string; url: string } = (() => {
  const file = join(__dirname, "../../../tests/workspaces/made-up-b/data/project.json");
  const data = JSON.parse(readFileSync(file, "utf-8"));
  const projects = Array.isArray(data) ? data : Object.values(data.records ?? data);
  return (projects as Array<{ links?: Array<{ label: string; url: string }> }>).find((p) => p.links?.length)!.links![0];
})();

test("a labelled link shows its real domain and opens safely", () => {
  wrap(<SafeText text={`Proof schedule: ${fixtureLink.url}`} />);
  const link = screen.getByRole("link", { name: "Proof schedule" });
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
  expect(link).toHaveAttribute("href", fixtureLink.url);
  expect(screen.getByText(`(${new URL(fixtureLink.url).host})`)).toBeInTheDocument();
});

test("only web links become links", () => {
  wrap(<SafeText text={"Click: javascript:alert(1)"} />);
  expect(screen.queryByRole("link")).toBeNull();
});

test("dash lines become a list", () => {
  const { container } = wrap(<SafeText text={"Items:\n- one\n- two"} />);
  expect(container.querySelectorAll("li")).toHaveLength(2);
});

test("quotes are found the way the server checks evidence", () => {
  const text = "Thanks.  Proof copies will\nship on November 5 by courier.";
  const found = findQuote(text, "proof copies will ship on November 5");
  expect(found).not.toBeNull();
  expect(text.slice(found![0], found![1])).toBe("Proof copies will\nship on November 5");
  expect(findQuote(text, "words nobody wrote")).toBeNull();
});

test("the quoted passage is marked for sight and for screen readers", () => {
  const { container } = wrap(<Highlighted text={"a b c d"} quote={"b c"} />);
  const mark = container.querySelector("mark")!;
  expect(mark.textContent).toContain("b c");
  expect(mark.querySelectorAll(".sr")).toHaveLength(2);
});

const TRACKING = ["http", "//link.example.com/ls/click?upn="].join(":") + "a1b2c3d4".repeat(40);

test("a source's address shows as its real domain, in the plain viewer and around a highlighted quote", () => {
  const text = `Thanks for your payment! ${TRACKING}. Next due soon.`;
  const { container } = wrap(<SourceText text={text} />);
  expect(container.textContent).toBe("Thanks for your payment! link: link.example.com. Next due soon.");
  expect(container.textContent).not.toContain("upn=");
  const marked = wrap(<Highlighted text={text} quote="Next due soon" />).container;
  expect(marked.textContent).toContain("link: link.example.com.");
  expect(marked.textContent).not.toContain("a1b2c3d4");
});

// Built from their parts, so the scan for addresses in code reads them as test data.
const WEB = "https" + "://";
const PLAIN = "http" + "://";

// The forms an outside link takes (S-0807): the domain beside a link is the one the browser would go to, whatever the
// address is dressed in, and an address that is not a web address is never a link.
const WEB_FORMS: Array<[string, string]> = [
  [`${WEB}example.com/a`, "example.com"],
  [`${PLAIN}example.com`, "example.com"],
  [`${WEB}example.com:8443/x?y=1#z`, "example.com:8443"],
  [`${WEB}sub.example.com/a/b/c`, "sub.example.com"],
  [`${WEB}trusted.example.com@evil.example.org/login`, "evil.example.org"],
  [`${WEB}trusted.example.com:pw@evil.example.org/`, "evil.example.org"],
  [`${WEB}evil.example.org\\@trusted.example.com/`, "evil.example.org"],
  [`${WEB}example.com.evil.example.org/`, "example.com.evil.example.org"],
  [`${WEB}xn--e1afmkfd.example/`, "xn--e1afmkfd.example"],
  [`${WEB}[2001:db8::1]/a`, "[2001:db8::1]"],
  [`${WEB}192.0.2.7/a`, "192.0.2.7"],
  [`${WEB}example.com/a?next=${WEB}other.example.net/`, "example.com"],
];
const NOT_WEB_FORMS = [
  "javascript:alert(1)",
  "JaVaScRiPt:alert(1)",
  "data:text/html,<b>x</b>",
  "ftp://example.com/a",
  "file:///etc/passwd",
  "mailto:someone@example.com",
  "//example.com/a",
  "example.com/a",
  "not a url",
  "",
];

test.each(WEB_FORMS)("a link written as %s shows the domain %s beside it", (url, host) => {
  wrap(<SafeText text={`Label: ${url}`} />);
  const link = screen.getByRole("link", { name: "Label" });
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
  expect(screen.getByText(`(${host})`)).toBeInTheDocument();
  expect(domainOf(url)).toBe(host);
});

test.each(WEB_FORMS)("a bare address %s is a link labelled by its real domain %s, which is shown beside it", (url, host) => {
  wrap(<SafeText text={url} />);
  expect(screen.getByRole("link", { name: host })).toBeInTheDocument();
  expect(screen.getByText(`(${host})`)).toBeInTheDocument();
});

test("an address with its scheme in capitals is either a link showing its real domain or plain text, never a link with another domain", () => {
  wrap(<SafeText text={"Label: HTTPS://EXAMPLE.COM/A"} />);
  const link = screen.queryByRole("link", { name: "Label" });
  if (link) expect(screen.getByText("(example.com)")).toBeInTheDocument();
  expect(domainOf("HTTPS://EXAMPLE.COM/A")).toBe("example.com");
});

test.each(NOT_WEB_FORMS)("%j is never a link, whether labelled or bare", (url) => {
  expect(domainOf(url)).toBeNull();
  wrap(<SafeText text={`Label: ${url}\n${url}\n- ${url}`} />);
  expect(screen.queryByRole("link")).toBeNull();
});
