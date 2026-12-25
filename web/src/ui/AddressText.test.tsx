import { render } from "@testing-library/react";
import { AddressText } from "./AddressText";

const broken = (root: Element) => Array.from(root.childNodes).map((n) => (n.nodeName === "WBR" ? "|" : n.textContent)).join("");

test("an address is one piece with what touches it, cut first at the @ and then only at a dot; its text is as given (S-2124)", () => {
  const { container } = render(<p><AddressText text="Anna Sample (anna.sample@example.com), later" /></p>);
  expect(container.textContent).toBe("Anna Sample (anna.sample@example.com), later");
  const whole = container.querySelector("[data-address]")!;
  expect(whole.textContent).toBe("(anna.sample@example.com),");
  expect(Array.from(whole.children).map(broken)).toEqual(["(anna.|sample@", "example.|com),"]);
});

test("a web address may break after a dot, and plain words get no break marks", () => {
  const { container } = render(<p><AddressText text="Open mail.example.com now" /></p>);
  expect(broken(container.querySelector("p")!)).toBe("Open mail.|example.|com now");
  expect(container.querySelector("[data-address]")).toBeNull();
  const plain = render(<p><AddressText text="Open the original. Then close it." /></p>);
  expect(plain.container.querySelectorAll("wbr")).toHaveLength(0);
});
