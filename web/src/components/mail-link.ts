// The way from a message's row to the message in the person's own mail (design 7.20): one menu entry, with the site it opens shown
// under its label, and none when the mailbox gave no address the app opens.
import { domainOf } from "./SafeText";
import type { MenuAction } from "./RowMenu";

export function inYourMail(link: string | null | undefined, t: (key: string, vars?: Record<string, string>) => string): MenuAction[] {
  const domain = link ? domainOf(link) : null;
  return link && domain ? [{ id: "in-your-mail", label: t("handled.message.open_mail"), note: t("handled.message.open_mail_at", { domain }), href: link }] : [];
}
