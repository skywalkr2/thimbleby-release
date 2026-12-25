// Secrets typed on the screen that no source's form holds: the keys an add-on says it needs, and the key that locks the
// backups. On a local app each is typed (or, for the backup key, made by the app) and kept on this computer; the settings
// hold only where. "Where it is kept instead" is the second choice, and a hosted app takes only that. What is kept is
// never shown again; the one key the app makes is shown once, in this component's own state, for the person to copy.
import { useQuery } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { api, ApiError, type S } from "../lib/api";

import { problemText } from "../lib/problem";
import { readable } from "../lib/records";
import { asReference } from "../lib/secret-ref";
import { inOrder, useAfterSave, useFreshFingerprint } from "../lib/settings-save";
import { useWords } from "../lib/wording";
import { MadeKey } from "./MadeKey";
import { SecretField } from "./SecretField";
import { Button } from "../ui/Button";
import { FormBlock } from "../ui/FormBlock";
import { Actions } from "../ui/Actions";
type How = "type" | "where" | "held";
type Held = Pick<S["SourceSecretView"], "where" | "name">;

/** How a secret is kept now, or null when it isn't set. */
export const heldOf = (state: Pick<S["AddonSecretView"], "where" | "name">): Held | null =>
  state.where === "none" ? null : { where: state.where, name: state.name };

/** One secret: its label, the box (or where it is kept), and a button that saves what was typed. */
export function KeptSecretRow(props: {
  id: string;
  label: string;
  saveLabel: string;
  local: boolean;
  held: Held | null;
  hint?: string;
  /** Saves it, typed or as where it is kept; the row clears itself when it is done. */
  onSave: (body: { value: string } | { reference: string }) => Promise<void>;
  /** Extra buttons beside Save. */
  more?: ReactNode;
  /** What the row still offers once a key is kept (a way to try it), beside the choice to type another. */
  whenHeld?: ReactNode;
}) {
  const { t } = useWords();
  const [typed, setTyped] = useState("");
  const [reference, setReference] = useState("");
  const [how, setHow] = useState<How>(props.held ? "held" : "type");
  const [round, setRound] = useState(0);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const byReference = !props.local || how === "where";
  const ready = how !== "held" && (byReference ? reference.trim() !== "" : typed.trim() !== "");
  const save = async () => {
    setBusy(true);
    setProblem("");
    try {
      await props.onSave(byReference ? { reference: asReference(reference) } : { value: typed.trim() });
      setTyped("");
      setReference("");
      setHow("held");
      setRound((n) => n + 1);
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setBusy(false);
    }
  };
  return (
    <FormBlock as="form"
      className="kept-secret"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready && !busy) void save();
      }}
    >
      <span className="setting-label" id={`${props.id}-label`}>
        {props.label}
      </span>
      <SecretField
        key={`${round}-${props.held?.where ?? "none"}`}
        id={props.id}
        labelId={`${props.id}-label`}
        label={props.label}
        local={props.local}
        held={props.held}
        reference={reference}
        onReference={setReference}
        pasted={typed}
        onPaste={setTyped}
        disabled={busy}
        describedBy={props.hint ? `${props.id}-hint` : undefined}
        onMode={setHow}
      />
      {props.hint && (
        <p className="hint" id={`${props.id}-hint`}>
          {props.hint}
        </p>
      )}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      {/* Once a key is kept, there is nothing to save or make until the person chooses to type another. */}
      {!(props.held && how === "held") ? (
        <Actions align="start">
          <Button variant="secondary" size="sm" type="submit" disabled={!ready || busy} aria-label={props.saveLabel}>
            {t(busy ? "secrets.saving" : "secrets.save")}
          </Button>
          {props.more}
        </Actions>
      ) : (
        props.whenHeld && <Actions align="start">{props.whenHeld}</Actions>
      )}
    </FormBlock>
  );
}

/** The keys one add-on says it needs, each a password box. Nothing is shown for an add-on that needs none. */
export function AddonSecrets(props: { plugin: string; name?: string; /** Nothing is asked for an add-on that is signed in: it has what it needs. */ unlessSignedIn?: boolean }) {
  const { t, has } = useWords();
  const afterSave = useAfterSave();
  const fingerprint = useFreshFingerprint();
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  const all = useQuery({ queryKey: ["addon-secrets"], queryFn: api.addonSecrets });
  const base = useId();
  const packs = useQuery({ queryKey: ["packs"], queryFn: api.packs, enabled: !!props.unlessSignedIn });
  const mine = all.data?.find((a) => a.plugin === props.plugin);
  if (!mine || mine.secrets.length === 0) return null;
  if (props.unlessSignedIn && packs.data?.installed.find((i) => i.name === props.plugin)?.signed_in === true) return null;
  const local = setup.data?.local ?? true;
  const addon = props.name ?? readable(props.plugin);
  const labelOf = (secret: string) => {
    const key = `secrets.addon.${props.plugin}.${secret}`;
    // The add-on's own words, else the plain words for a common kind of key, else its name made readable.
    return has(key) ? t(key) : has(`secrets.kind.${secret}`) ? t(`secrets.kind.${secret}`) : readable(secret);
  };
  return (
    <section className="kept-secrets" aria-labelledby={`${base}-title`}>
      <h3 id={`${base}-title`}>{t("secrets.addon.title")}</h3>
      <p className="hint">{t("secrets.addon.intro", { addon })}</p>
      {mine.secrets.map((s) => (
        <KeptSecretRow
          key={s.secret}
          id={`${base}-${s.secret}`}
          label={labelOf(s.secret)}
          saveLabel={t("secrets.addon.save_named", { label: labelOf(s.secret) })}
          local={local}
          held={heldOf(s)}
          onSave={async (body) => {
            const saved = await inOrder(async () => api.giveAddonSecret(props.plugin, s.secret, { ...body, fingerprint: await fingerprint() }));
            await afterSave(saved, { message: t("secrets.addon.saved", { label: labelOf(s.secret), addon }) });
          }}
        />
      ))}
    </section>
  );
}

/** The backup key on Settings, Backups. It is a closed, optional fold while there is nothing to lock. While copies go to a
    folder the person chose with no key, which is what Today's "Lock your backups" asks about, it is open and not called
    optional; it stays open once opened, so a key just made is still in sight to copy. */
export function BackupKeyFold() {
  const { t } = useWords();
  const backups = useQuery({ queryKey: ["backups"], queryFn: api.backups });
  const state = useQuery({ queryKey: ["backup-key"], queryFn: api.backupKey });
  const unlocked = (backups.data?.targets?.length ?? 0) > 0 && !!state.data && heldOf(state.data) === null;
  const [open, setOpen] = useState(false);
  const [asked, setAsked] = useState(false);
  if (unlocked && !asked) {
    setAsked(true);
    setOpen(true);
  }
  const title = t("backup_key.title");
  return (
    <details className="more-options" data-optional="backup-key" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>{unlocked ? title : t("backups.optional", { name: title })}</summary>
      <BackupKey bare />
    </details>
  );
}

/** The key that locks every backup copy: typed, or made by the app and shown once, or as where it is kept. */
export function BackupKey(props: { bare?: boolean }) {
  const { t } = useWords();
  const afterSave = useAfterSave();
  const fingerprint = useFreshFingerprint();
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  const state = useQuery({ queryKey: ["backup-key"], queryFn: api.backupKey });
  const base = useId();
  // The key the app just made, shown until the person says they have it. Held in this state only.
  const [made, setMade] = useState<string | null>(null);
  const [making, setMaking] = useState(false);
  const [problem, setProblem] = useState("");
  if (!state.data) return null;
  const local = setup.data?.local ?? true;
  const held = heldOf(state.data);
  const make = async () => {
    setMaking(true);
    setProblem("");
    try {
      const saved = await inOrder(async () => api.setBackupKey({ make: true, fingerprint: await fingerprint() }));
      setMade(saved.made ?? null);
      await afterSave(saved, { message: t("backup_key.made_saved") });
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setMaking(false);
    }
  };
  return (
    <section className="kept-secrets backups-block" aria-labelledby={props.bare ? undefined : `${base}-title`} aria-label={props.bare ? t("backup_key.title") : undefined}>
      {!props.bare && <h3 id={`${base}-title`}>{t("backup_key.title")}</h3>}
      <p className="hint">{t("backup_key.intro")}</p>
      {held && local && !made && <p className="hint">{t("backup_key.replace_note")}</p>}
      {/* Once a key has been made, the typed field and Make stay away until the person has copied it, so there is one thing to do. */}
      {!made && (
      <KeptSecretRow
        id={`${base}-key`}
        label={t("backup_key.label")}
        saveLabel={t("backup_key.save")}
        local={local}
        held={held}
        hint={held ? undefined : t("backup_key.none")}
        onSave={async (body) => {
          const saved = await inOrder(async () => api.setBackupKey({ ...body, fingerprint: await fingerprint() }));
          await afterSave(saved, { message: t("backup_key.saved") });
        }}
        more={
          local ? (
            <Button size="sm" disabled={making} onClick={() => void make()}>
              {t("backup_key.make")}
            </Button>
          ) : null
        }
      />
      )}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      {made && <MadeKey value={made} onDone={() => setMade(null)} />}
    </section>
  );
}
