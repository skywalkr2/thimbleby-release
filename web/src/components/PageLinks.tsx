// The person's quick links (design 7.9), a section of Settings of their own: a name and a web address each, shown in the menu
// under the person's initials. A link is added from a name and an address and removed from its row; both are saved at once with Undo, like
// every other setting. The server checks the list (how many, how long, a web address); this checks the address first so
// the person is told in plain words before anything is sent.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { api, ApiError } from "../lib/api";
import { problemText } from "../lib/problem";
import { inOrder, saveOnFresh, useAfterSave, valueIn } from "../lib/settings-save";
import { useWords } from "../lib/wording";
import { pageLinks, type PageLink } from "../shell/HeaderLinks";
import { Button } from "../ui/Button";
import { FormField } from "../ui/FormField";
import { RowList } from "../ui/RowList";
import { StateMark } from "../ui/StateMark";
import styles from "./PageLinks.module.css";
import { clearIfUnchanged } from "../lib/clear-if-unchanged";

const KEY = "ui.links";
/** The link being changed is no longer in the list. */
class LinkGone extends Error {}
const isLink = (a: PageLink, b: PageLink): boolean => a.name === b.name && a.address === b.address;
/** The same address, however it is written: capitals in the site, a slash at its end. */
const sameAddress = (a: string, b: string): boolean => {
  const plain = (address: string) => address.toLowerCase().replace(/\/+$/, "");
  return plain(a) === plain(b);
};
const WEB = /^https?:\/\/\S+$/i;
/** The longest name a link can have (the server's limit, shown beside the field rather than cut without a word). */
const NAME_MAX = 40;
/** What was typed as an address: a bare web address ("example.org/bank") gets https:// in front; anything that names another
 * kind of address (it has a scheme other than http or https) is left as typed so it is refused. */
export function webAddress(typed: string): string {
  const text = typed.trim();
  if (/^[a-z][a-z0-9+.-]*:/i.test(text) && !/^[^/\s]+:\d+(\/|$)/.test(text)) return text;
  return /^[^\s/]+\.[^\s/]+/.test(text) ? `https://${text.replace(/^\/\//, "")}` : text;
}

/** An address cut in the middle when it is long, so the site and the end of the path both show. */
export function middleCut(address: string, most = 56): string {
  if (address.length <= most) return address;
  const head = Math.ceil((most - 1) * 0.6);
  return `${address.slice(0, head)}…${address.slice(address.length - (most - 1 - head))}`;
}

export function PageLinks() {
  const { t } = useWords();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const base = useId();
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [problem, setProblem] = useState("");
  // The link being changed, as it was when Change was pressed, and what is typed for it; `gone` once the person was told it was taken out.
  const [editing, setEditing] = useState<{ was: PageLink; name: string; address: string; gone?: boolean } | null>(null);
  const item = settings.data?.items.find((i) => i.key === KEY);
  // Without the setting there is nothing to edit (an older server): the section says nothing.
  if (!item) return null;
  const links = pageLinks(item.value);
  const locked = item.locked || !item.editable;

  // A link is added to, changed in or taken out of the list as it is when the save's turn comes, never sent with the list as it was drawn.
  const save = async (how: (now: PageLink[]) => PageLink[], message: string, answered?: () => void): Promise<boolean> => {
    try {
      await inOrder(async () => {
        const saved = await saveOnFresh(client, (now) => ({ changes: { [KEY]: how(pageLinks(valueIn(now, KEY))) } }));
        setProblem("");
        answered?.();
        await afterSave(saved, { message });
      });
      return true;
    } catch (err) {
      if (err instanceof LinkGone) setEditing((now) => now && { ...now, gone: true });
      setProblem(err instanceof LinkGone ? t("settings.changed_since_opened") : err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
      return false;
    }
  };

  // A link's name or address is changed where it stands: the same checks as an add, and a link may keep its own address.
  const change = async (from: NonNullable<typeof editing>) => {
    const { was } = from;
    const entry = { name: from.name.trim(), address: webAddress(from.address) };
    if (!entry.name || !entry.address) return;
    if (!WEB.test(entry.address)) {
      setProblem(t("pages.bad_address", { name: entry.name }));
      return;
    }
    const there = links.find((l) => !isLink(l, was) && sameAddress(l.address, entry.address));
    if (there) {
      setProblem(t("pages.duplicate", { name: there.name }));
      return;
    }
    if (isLink(entry, was)) {
      setEditing(null);
      return;
    }
    await save(
      (now) => {
        // Taken out or changed elsewhere since: the person is told before it is put back.
        if (!now.some((l) => isLink(l, was))) {
          if (from.gone) return [...now.filter((l) => !sameAddress(l.address, entry.address)), entry];
          throw new LinkGone();
        }
        return now.map((l) => (isLink(l, was) ? entry : l));
      },
      t("pages.changed", { name: entry.name }),
      // What was typed on while the save ran stays, now on the link as it was saved.
      () => setEditing((now) => (now && isLink(now.was, was) ? (now.name === from.name && now.address === from.address ? null : { ...now, was: entry, gone: false }) : now)),
    );
  };

  const add = async () => {
    const [typedName, typedAddress] = [name, address];
    const entry = { name: name.trim(), address: webAddress(address) };
    if (!entry.name || !entry.address) return;
    if (!WEB.test(entry.address)) {
      setProblem(t("pages.bad_address", { name: entry.name }));
      return;
    }
    const there = links.find((l) => sameAddress(l.address, entry.address));
    if (there) {
      setProblem(t("pages.duplicate", { name: there.name }));
      return;
    }
    // The form is emptied when the save answers, before the screens read again; only fields still holding what was saved.
    await save(
      (now) => (now.some((l) => sameAddress(l.address, entry.address)) ? now : [...now, entry]),
      t("pages.added", { name: entry.name }),
      () => {
        clearIfUnchanged(setName, typedName);
        clearIfUnchanged(setAddress, typedAddress);
      },
    );
  };

  const editForm = (now: NonNullable<typeof editing>) => (
    <li key="editing" className={styles.link}>
      <form
        className={styles.edit}
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          void change(now);
        }}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.stopPropagation();
            setEditing(null);
            setProblem("");
          }
        }}
      >
        <FormField id={`${base}-en`} label={t("pages.name")} labelHidden>
          <input id={`${base}-en`} type="text" maxLength={NAME_MAX} value={now.name} onChange={(e) => setEditing({ ...now, name: e.target.value })} autoFocus />
        </FormField>
        <FormField id={`${base}-ea`} label={t("pages.address")} labelHidden>
          <input id={`${base}-ea`} type="url" inputMode="url" value={now.address} onChange={(e) => setEditing({ ...now, address: e.target.value })} />
        </FormField>
        <div>
          <Button type="submit" size="sm" variant="primary" disabled={!now.name.trim() || !now.address.trim()}>
            {t("pages.save")}
          </Button>
          <Button
            size="sm"
            variant="quiet"
            onClick={() => {
              setEditing(null);
              setProblem("");
            }}
          >
            {t("action.cancel")}
          </Button>
        </div>
      </form>
    </li>
  );

  return (
    <section className="settings-group" aria-labelledby="settings-section-links">
      <p className="hint">{t("pages.intro")}</p>
      {!locked && (
        <form
          className={styles.add}
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            void add();
          }}
        >
          <FormField id={`${base}-name`} label={t("pages.name")} hint={t("pages.name_hint", { n: name.length, max: NAME_MAX })}>
            <input id={`${base}-name`} type="text" maxLength={NAME_MAX} value={name} onChange={(e) => setName(e.target.value)} aria-describedby={`${base}-name-hint`} />
          </FormField>
          <FormField id={`${base}-address`} label={t("pages.address")} hint={t("pages.address_hint")}>
            <input id={`${base}-address`} type="url" inputMode="url" value={address} onChange={(e) => setAddress(e.target.value)} aria-describedby={[`${base}-address-hint`, problem && editing === null ? `${base}-problem` : ""].filter(Boolean).join(" ")} />
          </FormField>
          <Button type="submit" variant="primary" disabled={!name.trim() || !address.trim()}>
            {t("pages.add")}
          </Button>
        </form>
      )}
      {problem && (
        <p className="problem-note" id={`${base}-problem`} role="alert">
          {problem}
        </p>
      )}
      <RowList aria-label={t("pages.list")} data-quick-links="">
        {links.length === 0 && (
          <li className={styles.link}>
            <StateMark tone="neutral">{t("pages.none")}</StateMark>
          </li>
        )}
        {links.map((l, i) =>
          editing && isLink(l, editing.was) ? (
            editForm(editing)
          ) : (
            <li key={`${i}:${l.address}`} className={styles.link}>
              {locked ? (
                <span className={styles.name}>{l.name}</span>
              ) : (
                <button
                  type="button"
                  className={styles.name}
                  aria-label={t("pages.change_named", { name: l.name })}
                  title={l.name}
                  onClick={() => {
                    setEditing({ was: l, name: l.name, address: l.address });
                    setProblem("");
                  }}
                >
                  {l.name}
                </button>
              )}
              <span className={styles.address} title={l.address}>
                {middleCut(l.address)}
              </span>
              {!locked && (
                <Button
                  size="sm"
                  variant="quiet"
                  aria-label={t("pages.remove_named", { name: l.name })}
                  onClick={() => void save((now) => now.filter((x) => !isLink(x, l)), t("pages.removed", { name: l.name }))}
                >
                  {t("pages.remove")}
                </Button>
              )}
            </li>
          ),
        )}
        {/* The link was taken out elsewhere: what was typed for it stays until the person lets it go. */}
        {editing && !links.some((l) => isLink(l, editing.was)) && editForm(editing)}
      </RowList>
    </section>
  );
}
