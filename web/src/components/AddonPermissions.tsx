// What an add-on will ask for, shown before it is installed (design 3.11): one sheet that lists, from its catalog entry,
// what it can read and keep, what it reaches, and what it will ask for later, each group once, then Install or Cancel.
// Installing never grants a sign-in, a key or acting; the sheet says so and names them as asked later. Several add-ons that
// come in one file are listed under their own names. The cursor starts on the heading.
import { useId, useState, type ReactNode } from "react";
import { Heading } from "react-aria-components";
import type { S } from "../lib/api";
import { listOf, permissionGroups } from "../lib/packs";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { DialogFooter, ModalPanel, restoreFocus } from "./ModalPanel";

type Pack = S["PackView"];

function Groups(props: { pack: Pack; base: string }) {
  const { t, tn } = useWords();
  const { groups, nothingMore } = permissionGroups(props.pack.what, t, tn);
  return (
    <div className="pack-what">
      {groups.map((group) => (
        <div className="pack-part" key={group.key} data-permission-group={group.key}>
          <p className="what" id={`${props.base}-${group.key}`}>
            {group.title}
          </p>
          {group.note && <p className="hint">{group.note}</p>}
          <ul className="plain-list" aria-labelledby={`${props.base}-${group.key}`}>
            {group.lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      ))}
      {nothingMore && (
        <p className="hint" data-permission-group="nothing">
          {nothingMore}
        </p>
      )}
    </div>
  );
}

export function AddonPermissions(props: { packs: Pack[]; busy?: boolean; onInstall: () => void; onCancel: () => void }) {
  const { t } = useWords();
  const titleId = useId();
  const names = listOf(props.packs.map((p) => p.name), t("addons.group.and"));
  return (
    <ModalPanel titleId={titleId} onClose={props.onCancel}>
      <Heading slot="title" id={titleId} level={2}>
        {t("addons.perm.title", { names })}
      </Heading>
      <p className="hint">{t("addons.perm.intro")}</p>
      {props.packs.map((pack) => (
        <section key={pack.id} aria-label={pack.name}>
          {props.packs.length > 1 && <h3>{pack.name}</h3>}
          <Groups pack={pack} base={`${titleId}-${pack.id}`} />
        </section>
      ))}
      <DialogFooter>
        <Button onClick={props.onCancel}>{t("action.cancel")}</Button>
        <Button variant="primary" loading={props.busy} onClick={props.onInstall}>
          {t("addons.perm.install")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  );
}

/** Install behind the sheet: `ask(opener)` opens it for these add-ons, and its Install runs `install` once. Render
 * `sheet` once beside the button. */
export function useInstallSheet(packs: Pack[], install: () => void): { ask: (opener?: () => HTMLElement | null | undefined) => void; sheet: ReactNode } {
  const [opened, setOpened] = useState<{ opener?: () => HTMLElement | null | undefined } | null>(null);
  const close = () =>
    setOpened((current) => {
      if (current?.opener) restoreFocus(current.opener);
      return null;
    });
  const sheet = opened ? (
    <AddonPermissions
      packs={packs}
      onCancel={close}
      onInstall={() => {
        setOpened(null);
        install();
      }}
    />
  ) : null;
  return { ask: (opener) => setOpened({ opener }), sheet };
}
