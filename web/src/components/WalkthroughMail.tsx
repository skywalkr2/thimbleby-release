// The mail and calendar screen of the walkthrough (design 7.8): the services the person can connect, each in the state it
// is in. One not yet installed is installed and turned on with one button; one installed but off is turned on; then the
// one restart. Where the app can restart itself, one button does all of it (the click is the say-so, and the button says
// the app restarts), then shows "Sign in to {service}", so the sign-in window opens from the person's own click; otherwise
// the visible "Restart to finish connecting" stays, never made on its own. Once a service is connected the step leads with
// the result: what is connected and read, one question for who it is for, the set-aside choice as one line and Continue;
// the services list folds behind "Connect another". The core's own mail folder and calendar address are offered as
// "Add mail, calendar or folder". With no service listed and nothing read yet, the step is one sentence, one button and the way
// out the walkthrough already has (skip it).
import { screeningHintKey, useAssistantState } from "../lib/assistant-state";
import { useSortingCostWords } from "../lib/sorting-cost";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import { createPortal } from "react-dom";
import { api, ApiError, type S } from "../lib/api";
import { stillReading } from "../lib/olderRead";
import { serviceReachLines, waitsForRestart } from "../lib/packs";
import { problemText } from "../lib/problem";
import { useRestart } from "../lib/restart";
import { freshSettings, useAfterSave, useFreshFingerprint } from "../lib/settings-save";
import { useSignInWindow, type SignInAnnounced } from "../lib/sign-in-window";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Drawer } from "../ui/Drawer";
import { EmptyState } from "../ui/EmptyState";
import { Skeleton } from "../ui/Skeleton";
import { useSignOut } from "../lib/sign-out";
import { addonOfSignIn, SignOutConfirm } from "./SignIns";
import { Icon } from "../ui/Icon";
import { SetupAccountRow } from "./SetupAccountRow";
import { accountStates } from "../lib/connections";
import { CalendarOffer, type MailboxTyped, mailboxHolds, MailServiceConnect, NO_MAILBOX_TYPED, OTHER_MAILBOX } from "./MailServiceConnect";
import { partKind } from "../lib/connection-cards";
import { useRemoveSource } from "./Sources";
import { ReadToken } from "./ReadToken";
import { FormBlock } from "../ui/FormBlock";
import { useContinue } from "../lib/walkthrough-continue";
import { Actions } from "../ui/Actions";
import { RowList } from "../ui/RowList";
import { FullReadChoice } from "./FullReadChoice";
import { OlderReadWaiting } from "./OlderReadWaiting";
import { AccountSideQuestion, accountAnswered } from "./AccountSideQuestion";
import { SkipConfirm } from "./SkipConfirm";
import { listOf } from "./SourceSides";
import styles from "./WalkthroughMail.module.css";
import { Row } from "../ui/Row";
import { InRowActions } from "../ui/rowContext";
import { refreshEverything, useWrite } from "../lib/write";

type Pack = S["PackView"];
type Installed = S["InstalledPackView"];
type SignIn = S["SignInView"];
type Source = S["WatchSourceView"];

/** Where a service stands on the way to being read. */
export type ServiceState = "not_installed" | "off" | "restart" | "problem" | "ready";

export interface Service {
  id: string;
  name: string;
  summary: string;
  /** Who made it, when the catalog says; empty for an add-on that is here but not listed. */
  publisher: string;
  /** Made by the app's own maintainers: the product, not the publisher's account, is named as its maker. */
  maintainers: boolean;
  reads: Array<"mail" | "calendar">;
  state: ServiceState;
  /** Why an add-on that is on isn't running, in the app's words. */
  reason: string;
  /** The app can install it from here (the add-on is listed with a release it understands). */
  installable: boolean;
  /** Where its download is kept, when the catalog says: a private one needs an access key for it. */
  releaseHost: string | null;
  what: S["PackSummary"];
}

/** A service is an add-on that signs in to something and reads mail or a calendar. */
const connects = (what: S["PackSummary"]) => (what.reads ?? []).length > 0 && what.reaches.sign_ins.length > 0;

/** The services to offer: the catalogs' entries, then add-ons already here that the catalogs don't list. */
export function servicesFrom(available: Pack[], installed: Installed[]): Service[] {
  const running = new Map(installed.map((i) => [i.name, i]));
  const found = new Map<string, Service>();
  const stateOf = (here: Installed | undefined): { state: ServiceState; reason: string } => {
    if (!here) return { state: "not_installed", reason: "" };
    if (!here.enabled) return { state: "off", reason: "" };
    if (waitsForRestart(here)) return { state: "restart", reason: "" };
    if (here.state === "enabled") return { state: "ready", reason: "" };
    return { state: "problem", reason: here.reason ?? "" };
  };
  for (const pack of available) {
    if (!connects(pack.what) || found.has(pack.id)) continue;
    const here = pack.installed_version != null ? running.get(pack.id) : undefined;
    found.set(pack.id, {
      id: pack.id,
      name: pack.name,
      summary: pack.summary,
      publisher: pack.publisher,
      maintainers: pack.maintainers,
      reads: pack.what.reads ?? [],
      ...stateOf(here),
      installable: !!pack.installable,
      releaseHost: pack.release_host ?? null,
      what: pack.what,
    });
  }
  for (const item of installed) {
    if (!connects(item.what) || found.has(item.name)) continue;
    found.set(item.name, {
      id: item.name,
      name: item.name,
      summary: item.description,
      publisher: "",
      maintainers: false,
      reads: item.what.reads ?? [],
      ...stateOf(item),
      installable: false,
      releaseHost: null,
      what: item.what,
    });
  }
  return [...found.values()];
}

/** A source's name inside a sentence after the first: a capital that only starts the name ("Your calendar") is lower-cased. */
const midSentence = (name: string, at: number) => (at > 0 && /^[A-Z][a-z]/.test(name) ? name[0].toLowerCase() + name.slice(1) : name);

/** The setting that decides whether the assistant sorts the mail the rules can't place; it is on unless set to rules. */
const SORTING = "watch.sorting";
/** The name the confirmed "I'll say later" of the account question is kept under, beside the setup's skips. */
const SIDES_LATER = "mail_sides";
/** How often the accounts are looked at again while any of them is still being read. */
const WATCH_EVERY_MS = 4000;

/** Whether the assistant sorts what the rules can't, from sender, subject and category only: a setting the running app
 *  takes in at once, saved like any other, with its read-back and Undo. */
function SortingSwitch(props: { estimate?: boolean; /** The privacy sentence sits behind a fold of its own, as each service's access does on its card. */ folded?: boolean }) {
  const { t } = useWords();
  const afterSave = useAfterSave();
  const fresh = useFreshFingerprint();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const [problem, setProblem] = useState("");
  const assistant = useAssistantState();
  const cost = useSortingCostWords(props.estimate !== false && (assistant === "active" || assistant === null));
  // The choice that was being saved, so Try again saves the same one.
  const [again, setAgain] = useState(false);
  const on = settings.data?.items.find((i) => i.key === SORTING)?.value !== "rules";
  const change = async (next: boolean) => {
    setProblem("");
    setAgain(next);
    try {
      const saved = await api.saveSettings({ changes: { [SORTING]: next ? "ai" : "rules" }, reset: [], fingerprint: await fresh() });
      // The tick itself shows the choice: a setup step raises no message for each one.
      await afterSave(saved, { quiet: true });
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    }
  };
  return (
    <FormBlock data-sorting="">
      <label className="check-line">
        <input type="checkbox" checked={on} disabled={settings.isPending} onChange={(e) => void change(e.target.checked)} />
        <span>{t("walkthrough.mail.sorting")}</span>
      </label>
      {props.folded ? (
        <details className="more-options" data-sorting-privacy="">
          <summary>{t("walkthrough.mail.sorting_reads")}</summary>
          <p className="hint">{t(screeningHintKey(assistant))}</p>
        </details>
      ) : (
        <p className="hint">{t(screeningHintKey(assistant))}</p>
      )}
      {cost && <p className="hint" data-sorting-cost="">{cost}</p>}
      {problem && (
        <div className="problem-note" role="alert">
          <p>{problem}</p>
          <Button onClick={() => void change(again)}>
            {t("action.try_again")}
          </Button>
        </div>
      )}
    </FormBlock>
  );
}

/** One line saying how the mail is sorted: the assistant looks at each message and the rules only give it hints, with a typical
 *  day's cost where the switch is, and Change opening the switch in place. */
function SetAsideLine() {
  const { t } = useWords();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const assistant = useAssistantState();
  const cost = useSortingCostWords(assistant === "active" || assistant === null);
  const [open, setOpen] = useState(false);
  const on = settings.data?.items.find((i) => i.key === SORTING)?.value !== "rules";
  const asideKey = !on ? "walkthrough.mail.aside.off" : assistant === "skipped" || assistant === "removed" ? "walkthrough.mail.aside.no_ai" : assistant === "waiting" ? "walkthrough.mail.aside.waiting" : "walkthrough.mail.aside.on";
  return (
    <FormBlock data-set-aside-line="">
      <p className="hint">
        {t(asideKey)}
        {on && cost && !open && (
          <>
            {" "}
            <span data-sorting-cost="">{cost}</span>
          </>
        )}{" "}
        <span aria-hidden="true">·</span>{" "}
        <Button variant="quiet" className={styles.link} aria-expanded={open} onClick={() => setOpen((x) => !x)}>
          {t("walkthrough.mail.aside.change")}
        </Button>
      </p>
      {open && <SortingSwitch />}
    </FormBlock>
  );
}

/** A mailbox connected on this visit whose service has steps for its calendar: the offer belongs to the step, not to the form that
 * connected the mailbox, which goes once the account is listed. It shows under that account's row until it is answered or the
 * step is left. `typed` is what its box holds. */
export type CalendarOffered = { service: S["MailServiceView"]; address: string; typed: string };

/** Whether an offer's box holds something its person can still add or clear: the offer shows under its mailbox's row, so one whose
 * mailbox was removed holds nothing back (and is there again when the removal is undone). */
export const calendarHolds = (calendars: CalendarOffered[], sources: S["WatchSourceView"][] | undefined) =>
  calendars.some((c) => c.typed.trim() !== "" && (sources ?? []).some((s) => s.enabled && s.connector === "mailbox" && s.label === c.address));

export function WalkthroughMail(props: {
  /** The app runs on the person's own computer, where Settings offers Delete everything. */
  local: boolean;
  onChooseSource: (plugin: string | null, kind?: string) => void;
  /** The calendars offered for the mailboxes connected on this visit, held by the walkthrough so that they outlive a form opened here. */
  calendars: CalendarOffered[];
  onCalendars: Dispatch<SetStateAction<CalendarOffered[]>>;
  /** What is typed for a mailbox and not connected yet, held by the walkthrough for the same reason. */
  typed: MailboxTyped;
  onTyped: Dispatch<SetStateAction<MailboxTyped>>;
  onOpenAddons: () => void;
}) {
  const { t } = useWords();
  const client = useQueryClient();
  const removal = useRemoveSource();
  const restart = useRestart();
  const packs = useQuery({ queryKey: ["packs"], queryFn: api.packs });
  const signIns = useQuery({ queryKey: ["sign-ins"], queryFn: api.signIns });
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  const sources = useQuery({ queryKey: ["watch"], queryFn: api.watchSources, refetchInterval: (q) => (stillReading(q.state.data ?? []) ? WATCH_EVERY_MS : false) });
  const business = useQuery({ queryKey: ["business"], queryFn: api.business });
  const mailServices = useQuery({ queryKey: ["mail-services"], queryFn: api.mailServices });
  const setupView = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  // What happens to the mail once read depends on whether there is an AI account to read it.
  const aiReady = !!setupView.data?.steps.find((s) => s.id === "ai")?.done;
  const firstGo = t(aiReady ? "walkthrough.mail.first_go" : "walkthrough.mail.first_go_no_ai");
  const hasMailGuide = (mailServices.data?.length ?? 0) > 0;
  // Once an account is connected the ways to add another are in one panel over the step, opened by "Connect another account".
  const [panel, setPanel] = useState(false);
  const holds = mailboxHolds(props.typed);
  const [mailbox, setMailbox] = useState(holds);
  const addButton = useRef<HTMLButtonElement>(null);
  const known = useRef<number | null>(null);
  const result = useRef<HTMLDivElement>(null);
  const shown = useRef<boolean | null>(null);

  // After the app comes back the add-ons that were waiting for it are running: read their state again.
  useEffect(() => {
    if (restart.phase === "done") void refreshEverything(client);
  }, [restart.phase, client]);

  const services = packs.data ? servicesFrom(packs.data.available, packs.data.installed) : [];
  // A list of add-ons that couldn't be read is not one without a mail add-on: the step says so. The app asks for it again by itself.
  const unread = packs.data?.enabled ? packs.data.feeds.find((feed) => feed.error)?.error : undefined;
  const [asking, setAsking] = useState(false);
  const askAgain = async () => {
    setAsking(true);
    try {
      client.setQueryData(["packs"], await api.refreshPacks());
    } catch {
      // The step goes on saying why the list isn't there.
    } finally {
      setAsking(false);
    }
  };
  const read = (sources.data ?? []).filter((s) => s.enabled && (s.reads ?? []).length > 0);
  // A connected service: running, with every sign-in of it signed in. What it reads is the sources of its add-on.
  // The sign-ins and the sources are two reads that land one after the other, so right after a sign-in the sources can be known
  // while the sign-ins still say signed out: a service whose every source reads as a signed-in account counts as connected then
  // too, so its sources are one account's row from the first moment and never first loose rows that then merge.
  const readsSignedIn = (id: string) => {
    const own = read.filter((s) => addonOfSignIn(s.connector) === id);
    return own.length > 0 && own.every((s) => s.account_state === "signed_in");
  };
  const connected = services
    .filter((service) => {
      const mine = (signIns.data ?? []).filter((s) => addonOfSignIn(s.name) === service.id);
      return service.state === "ready" && mine.length > 0 && (mine.every((s) => s.status === "signed_in") || readsSignedIn(service.id));
    })
    .map((service) => {
      // The service as the person knows it: the catalog's name, or for an add-on no catalog lists, its sign-in's own label.
      const mine = (signIns.data ?? []).filter((s) => addonOfSignIn(s.name) === service.id);
      const title = service.name !== service.id ? service.name : (mine[0]?.label ?? service.name);
      return { service, title, reads: read.filter((s) => addonOfSignIn(s.connector) === service.id) };
    });
  // A service with more than one account: each source's label is followed by its account, so two inboxes can be told apart.
  const accountsOf = (addon: string | null) => [...new Set(read.filter((s) => addonOfSignIn(s.connector) === addon).flatMap((s) => (s.account ? [s.account] : [])))];
  const labelOf = (source: Source) =>
    source.account && accountsOf(addonOfSignIn(source.connector)).length > 1 && !source.label.includes(source.account)
      ? t("walkthrough.mail.source_with_account", { source: source.label, account: source.account })
      : source.label;
  // A source's name without its account, for the row of that account: the app names a source of several accounts by its account.
  const shortOf = (source: Source) => (source.account && source.label.endsWith(`, ${source.account}`) ? source.label.slice(0, -(source.account.length + 2)) : source.label);
  // The service as the person knows it: the catalog's name, or for an add-on no catalog lists, its sign-in's own label.
  const displayName = (service: Service) =>
    service.name !== service.id ? service.name : ((signIns.data ?? []).find((s) => addonOfSignIn(s.name) === service.id)?.label ?? service.name);
  const covered = new Set(connected.flatMap((c) => c.reads.map((s) => s.id)));
  // A source whose account has signed out (or whose sign-in ran out) reads nothing: setup doesn't list it (Settings › Connections does),
  // so signing out of the only account returns the step to its start.
  const stopped = (s: Source) => s.account_state === "signed_out" || s.account_state === "expired";
  const loose = read.filter((s) => !covered.has(s.id));
  const others = loose.filter((s) => !stopped(s));
  // A mailbox and the connection that reads its sent mail are one mailbox to the person: one row, one question, one Remove.
  const partsOf = (source: Source) => others.filter((s) => s.mailbox === source.id);
  const isPart = (s: Source) => !!s.mailbox && others.some((o) => o.id === s.mailbox);
  const mailboxes = others.filter((s) => !isPart(s));
  // Connections added here that read neither mail nor a calendar (a folder, a feed): listed with the rest, each with Remove.
  const besides = (sources.data ?? []).filter((s) => s.enabled && (s.reads ?? []).length === 0);
  const hasResult = connected.length > 0;
  // Something is connected: an add-on's account, a mailbox connected another way, or a folder or feed. The step then lists them
  // and goes on with Continue.
  const any = hasResult || others.length > 0 || besides.length > 0;
  // The accounts signed in or read, by the address the person knows them by: from the sign-ins and from the sources, so a list
  // that arrives a moment before the other never makes an account look new.
  const names = [
    ...new Set([
      ...(signIns.data ?? []).flatMap((s) => (s.several ? (s.accounts ?? []).filter((a) => a.status === "signed_in").map((a) => a.address) : s.status === "signed_in" && s.account ? [s.account] : [])),
      ...read.filter((s) => s.account && !stopped(s)).map((s) => s.account as string),
      ...mailboxes.filter((s) => !s.account).map((s) => labelOf(s)),
    ]),
  ].filter((n) => !!n);
  // How many accounts are signed in or read, one with no address known counted too: when it grows while the panel is open, the sign-in
  // worked and the panel closes.
  const count = names.length + (signIns.data ?? []).filter((s) => !s.several && s.status === "signed_in" && !s.account).length;
  // The accounts that joined while the panel was open, named under the list once it has closed.
  const [added, setAdded] = useState<string[]>([]);
  // What the last sign-in here answered about sending and about what the person didn't allow: kept here, since the row it was
  // started from goes once the account is connected.
  const [answer, setAnswer] = useState<SignInAnnounced | null>(null);
  const knownNames = useRef<string[]>([]);
  const namesKey = names.join("\n");
  const { calendars, onCalendars } = props;
  const calendarFor = (source: Source) => (source.connector === "mailbox" ? calendars.find((c) => c.address === source.label) : undefined);
  const onMailbox = (service: S["MailServiceView"], address: string) => onCalendars((was) => [...was.filter((c) => c.address !== address), { service, address, typed: "" }]);
  const calendarTyped = calendarHolds(calendars, sources.data);
  // The mailbox's boxes are in the panel once something is connected: with something typed in them it stays open, or opens when they
  // move there, so what was typed is never out of sight.
  useEffect(() => {
    if (any && holds) setPanel(true);
  }, [any, holds]);
  // "I'll say later", once confirmed, is kept with the setup's other answers (not in this screen), so Back and Continue keep it.
  const later = setupView.data?.sides_later ?? false;
  useEffect(() => {
    if (!panel) {
      known.current = null;
      return;
    }
    // The count can dip while the readings settle after a sign-in: the lowest count seen since the panel opened is the one to beat.
    if (known.current === null || count < known.current) {
      known.current = count;
      knownNames.current = namesKey ? namesKey.split("\n") : [];
    } else if (count > known.current) {
      setAdded(namesKey.split("\n").filter((n) => n && !knownNames.current.includes(n)));
      if (holds) known.current = count;
      else setPanel(false);
      // An account signed in after the answer was left for later has not been left: it is asked.
      if (later) void api.reopenStep(SIDES_LATER).then(() => client.invalidateQueries({ queryKey: ["setup"] }));
    }
  }, [panel, count, namesKey, later, client, holds]);

  // Continue is the walkthrough's own, in the footer on the column's edge like every other step's: it comes once something is
  // connected (or the step was done or left for later), so this step draws none of its own and only says that it can be pressed.
  // With a side beside Personal, an account is asked what it is for, and the step goes on only once each is answered; the step's own
  // Skip (confirmed) is the way to leave it, and the account then stays not assigned.
  const sideIds = [...(business.data?.personal ? [business.data.personal] : []), ...(business.data?.sides ?? []).map((x) => x.project)];
  const askedFor = (business.data?.sides ?? []).length > 0 ? [...connected.flatMap((c) => c.reads), ...others].filter((x) => !x.mailbox).map((x) => x.account ?? x.id).filter((a, i, all) => all.indexOf(a) === i) : [];
  const unanswered = askedFor.filter((account) => !accountAnswered([...connected.flatMap((c) => c.reads), ...others].filter((x) => (x.account ?? x.id) === account), sideIds));
  // An account is known by its address; a mailbox with none is named as its row is, never by its id.
  const nameOf = (account: string) => {
    const source = others.find((s) => !s.account && s.id === account);
    return source ? labelOf(source) : account;
  };
  const [askingLater, setAskingLater] = useState(false);
  const leaveLater = async () => {
    setAskingLater(false);
    await api.skipStep(SIDES_LATER);
    await client.invalidateQueries({ queryKey: ["setup"] });
  };
  const waitingOnSides = unanswered.length > 0 && !later;
  // While mail or a calendar is still being read it keeps coming in, and with an AI account the next screen shows where it is (a
  // folder or a feed never brings the line, and without an AI account no screen waits for the reading); an account whose "Read in full from"
  // is still unanswered makes Continue ask first, so going on is never the same as skipping the question by accident.
  const comingIn = read.filter((s) => stillReading([s]));
  const comesIn = t(comingIn.some((s) => (s.reads ?? []).includes("mail")) ? "walkthrough.mail.keeps_coming" : "walkthrough.mail.keeps_coming_calendar");
  const comingNote = comingIn.length === 0 ? undefined : aiReady ? `${comesIn} ${t("walkthrough.mail.keeps_coming_next")}` : comesIn;
  const unansweredRead = (sources.data ?? []).some((s) => s.full_read_open);
  useContinue(any ? { run: async () => true, note: comingNote, confirmFirst: unansweredRead && !waitingOnSides ? "mail_full_read" : undefined, disabled: waitingOnSides || calendarTyped, why: waitingOnSides ? t(unanswered.length === 1 ? "walkthrough.mail.account_for.needed_one" : "walkthrough.mail.account_for.needed_other", { account: nameOf(unanswered[0]), n: unanswered.length }) : calendarTyped ? t("walkthrough.mail.calendar_typed") : undefined } : null);
  // A result that appears while the screen is open (the sign-in just finished) takes the cursor to its first field.
  useEffect(() => {
    const was = shown.current;
    shown.current = hasResult;
    if (was === false && hasResult) {
      const first = result.current?.querySelector<HTMLElement>("input[type=checkbox], button");
      first?.focus();
    }
  }, [hasResult]);

  if (packs.isPending) return <Skeleton />;
  const waiting = services.some((s) => s.state === "restart");
  const canRestart = !!status.data?.can_restart;
  // Nothing to sign in to and nothing read: the step says so once, with one button for what can be connected now.
  const nothingYet = services.length === 0 && read.length === 0;
  const firstCard = !any && services.length > 0;
  const hasSides = (business.data?.sides ?? []).length > 0;

  const restartNote = waiting && (
    <div className="restart-step" role="status">
      <p>{t(canRestart ? "walkthrough.mail.restart_why" : "walkthrough.mail.restart_manual")}</p>
      {canRestart && (
        <Actions align="end">
          <Button variant="primary" disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
            {restart.waiting ? t("walkthrough.mail.restarting") : t("walkthrough.mail.restart")}
          </Button>
        </Actions>
      )}
      {restart.phase === "refused" && restart.problem && (
        <p className="problem-note" role="alert">
          {restart.problem}
        </p>
      )}
      {restart.phase === "stuck" && (
        <p className="problem-note" role="alert">
          {t("restart.stuck")}
        </p>
      )}
    </div>
  );
  const calendarOffer = (source: Source) => {
    const offer = calendarFor(source);
    if (!offer) return undefined;
    return (
      <CalendarOffer
        service={offer.service}
        address={offer.typed}
        covered={panel}
        onDone={() => onCalendars((was) => was.filter((c) => c.address !== offer.address))}
        onAddress={(typed) => onCalendars((was) => was.map((c) => (c.address === offer.address ? { ...c, typed } : c)))}
      />
    );
  };
  /** The panel closed by the person: what was typed there and not connected was said to be discarded. */
  const closePanel = () => {
    setPanel(false);
    props.onTyped(NO_MAILBOX_TYPED);
  };
  const mailboxForm = { selectId: MAIL_GUIDE_PICK, onMailbox, typed: props.typed, onTyped: props.onTyped };
  // From the panel: Another mailbox goes straight to the mailbox's own fields, anything else to the list of kinds.
  const openOther = (kind?: string) => {
    setPanel(false);
    props.onChooseSource(null, kind);
  };
  // The services that can still take an account: not yet on, not yet signed in, or able to hold more than one account.
  const addable = services.filter((service) => {
    const mine = (signIns.data ?? []).filter((s) => addonOfSignIn(s.name) === service.id);
    return service.state !== "ready" || mine.length === 0 || mine.some((s) => s.status !== "signed_in" || s.several);
  });
  const mailAt = props.onChooseSource;
  // An account just connected says so in its own row, above the question it is asked there.
  const newNames = added.filter((n) => names.includes(n));
  const inRows = new Set([...connected.flatMap((c) => c.reads.map((s) => s.account ?? "")), ...mailboxes.map((s) => s.account ?? labelOf(s))]);
  const newsOf = (name: string) =>
    newNames.includes(name) ? (
      <p key={name} className="hint" role="status" data-account-added="">
        {t("walkthrough.mail.added", { account: name })}
        {unanswered.includes(name) && !later ? ` ${t("walkthrough.mail.added.ask")}` : ""}
      </p>
    ) : undefined;
  // What an account is for, and under the last question still open the way to leave them for later.
  const questionFor = (mine: Source[], account: string) => (
    <>
      <AccountSideQuestion sources={mine} account={account} later={later} personal={business.data?.personal ?? null} sides={business.data?.sides ?? []} />
      {waitingOnSides && mine.some((s) => (s.account ?? s.id) === unanswered[unanswered.length - 1]) && (
        <div>
          <Button size="sm" data-sides-later="" onClick={() => setAskingLater(true)}>
            {t("walkthrough.mail.account_for.later")}
          </Button>
        </div>
      )}
    </>
  );
  // What the lists are called: accounts that are being read, or, with no AI account to read them (or for a folder or a feed
  // alone), only what is connected.
  const listName = (accounts: boolean) => t(aiReady && accounts ? "walkthrough.mail.accounts_label" : "walkthrough.mail.connected_label");

  return (
    <div className="mail-step">
      {any && (
        <div ref={result} data-mail-result="">
          {connected.map(({ service, title, reads }) => {
            // With several accounts the headline counts them; each account is one row either way, in the order the accounts first appear.
            const several = accountsOf(service.id).length > 1;
            const groups = [...new Set(reads.map((s) => s.account ?? ""))];
            const needing = several ? groups.filter((account) => accountStates(reads.filter((s) => (s.account ?? "") === account)).some((a) => a.need !== null)).length : 0;
            return (
              <FormBlock as="section" key={service.id} data-reading="" data-connected={service.id}>
                <p className="what">
                  {/* Counted from how each account stands, so the headline never says "connected" over a row that needs signing in. */}
                  {needing === 0 ? (
                    <strong>{t("walkthrough.mail.result.connected", { service: title })}</strong>
                  ) : (
                    <strong>{t("walkthrough.mail.result.some", { service: title, ok: groups.length - needing, n: groups.length })}</strong>
                  )}
                  {reads.length > 0 && needing === 0 && several && <> {t(!aiReady ? "walkthrough.mail.result.accounts_waiting" : "walkthrough.mail.result.accounts", { n: groups.length })}</>}
                </p>
                {reads.length > 0 && <p className="hint">{firstGo}</p>}
                {/* One row for each account: its address, what is read there, how it stands and who it is for. */}
                <ul className="account-rows" aria-label={listName(true)} data-account-rows="">
                  {groups.map((account) => {
                    const mine = reads.filter((s) => (s.account ?? "") === account);
                    // An account the service no longer lets in says since when and offers Sign in again, in the same row.
                    const need = accountStates(mine).find((a) => a.need !== null);
                    return (
                      <SetupAccountRow
                        key={account}
                        address={account}
                        service={title}
                        reads={listOf(mine.map(shortOf).map((n, i) => midSentence(n, i)))}
                        sources={mine}
                        // With several accounts the service is said once, above the rows.
                        grouped={several}
                        need={need}
                        news={newsOf(account)}
                        below={
                          <>
                            <OlderReadWaiting sources={mine} leaveRestart />
                            <FullReadChoice sources={mine} account={account} />
                          </>
                        }
                        action={(() => {
                          const mineIn = (signIns.data ?? []).filter((s) => addonOfSignIn(s.name) === service.id);
                          const item = mineIn.find((s) => (s.accounts ?? []).some((a) => a.address === account) || s.account === account) ?? (account === "" ? mineIn[0] : undefined);
                          return item ? <AccountSignOut item={item} address={account} /> : undefined;
                        })()}
                        question={hasSides ? questionFor(mine, account || labelOf(mine[0])) : undefined}
                      />
                    );
                  })}
                </ul>
              </FormBlock>
            );
          })}
          {others.length + besides.length > 0 && (
            // A mailbox connected another way is one row too, with its own Remove, and so is a folder or feed added here.
            <FormBlock data-reading="">
              <ul className="account-rows" aria-label={listName(others.length > 0)} data-account-rows="">
                {[...mailboxes, ...besides].map((source) => (
                  <SetupAccountRow
                    key={source.id}
                    address=""
                    service={labelOf(source)}
                    reads={partsOf(source).some((s) => partKind(s) === "sent") ? t("walkthrough.mail.with_sent") : ""}
                    grouped
                    sources={[source, ...partsOf(source)]}
                    below={
                      <>
                        <OlderReadWaiting sources={[source, ...partsOf(source)]} leaveRestart />
                        <FullReadChoice sources={[source, ...partsOf(source)]} account={labelOf(source)} />
                        {calendarOffer(source)}
                      </>
                    }
                    action={
                      <Button variant="quiet" onClick={() => removal.remove(source)}>
                        {t("sources.remove")} <span className="sr">{labelOf(source)}</span>
                      </Button>
                    }
                    news={newsOf(source.account ?? labelOf(source))}
                    question={hasSides && others.includes(source) ? questionFor([source], labelOf(source)) : undefined}
                  />
                ))}
              </ul>
              {!hasResult && others.length > 0 && <p className="hint">{firstGo}</p>}
              {!hasResult && others.length === 0 && !aiReady && (
                <p className="hint" data-besides-wait="">
                  {t("walkthrough.mail.besides_no_ai")}
                </p>
              )}
              {removal.dialog}
            </FormBlock>
          )}
        </div>
      )}
      {askingLater && <SkipConfirm step="mail_sides" onCancel={() => setAskingLater(false)} onConfirm={() => void leaveLater()} />}
      {/* One signed in and with nothing read there has no row to say it in. */}
      {any && newNames.some((n) => !inRows.has(n)) && (
        <FormBlock>{newNames.filter((n) => !inRows.has(n)).map(newsOf)}</FormBlock>
      )}
      {any && answer && <ActAnswer answer={answer} />}
      {any && (
        <FormBlock>
          <div>
            <Button ref={addButton} variant="secondary" size="sm" icon="plus" aria-haspopup="dialog" onClick={() => {
                setAdded([]);
                setPanel(true);
              }}>
              {t("walkthrough.mail.connect_another")}
            </Button>
          </div>
        </FormBlock>
      )}
      {any && (sources.data ?? []).some((s) => s.reading?.phase === "held" && s.reading.why === "restart") && (
        <p className="hint" role="status" data-restart-once="">
          {t("walkthrough.mail.restart_after_setup")}
        </p>
      )}
      {(hasResult || others.length > 0) && <SetAsideLine />}
      {any && (
        <Drawer open={panel} title={t("walkthrough.mail.panel.title")} dirty={holds} onClose={closePanel}>
          {panel && (
            <div className={styles.panel} data-mail-panel="">
              {addable.length > 0 && (
                <>
                  <p className="what" id="mail-panel-services">
                    {t("walkthrough.mail.services")}
                  </p>
                  <RowList aria-labelledby="mail-panel-services">
                    {addable.map((service) => (
                      <ServiceRow
                        key={service.id}
                        service={service}
                        title={displayName(service)}
                        plain={false}
                        panel
                        signIns={(signIns.data ?? []).filter((s) => addonOfSignIn(s.name) === service.id)}
                        onOpenAddons={props.onOpenAddons}
                        canRestart={canRestart}
                        canUseMailbox={hasMailGuide}
                        onAnswer={setAnswer}
                        onMailbox={() => undefined}
                      />
                    ))}
                  </RowList>
                </>
              )}
              {restartNote}
              <MailServiceConnect {...mailboxForm} onConnected={() => setPanel(false)} onPick={(id) => id === OTHER_MAILBOX && openOther("mailbox")} />
              <FormBlock>
                <Actions align="end">
                  <Button variant="quiet" onClick={() => openOther()}>
                    {t("walkthrough.mail.other")}
                  </Button>
                </Actions>
              </FormBlock>
            </div>
          )}
        </Drawer>
      )}
      {/* With no account yet the services, the restart note and the plain mailbox are one centred card: the services as rows to sign in
          with, the mailbox the quieter choice under them. */}
      {!any && (
        <div className={firstCard ? styles.first : styles.plain} data-first-card={firstCard ? "" : undefined}>
          {services.length > 0 && (
            <>
              <div className={styles.lead} data-first-account="">
                <h3 className={styles.leadTitle} id="mail-services">
                  {t("walkthrough.mail.none_title")}
                </h3>
                <p className="hint">{t("walkthrough.mail.first_account")}</p>
              </div>
              <RowList aria-labelledby="mail-services">
                {services.map((service) => (
                  <ServiceRow
                    key={service.id}
                    service={service}
                    title={displayName(service)}
                    plain
                    signIns={(signIns.data ?? []).filter((s) => addonOfSignIn(s.name) === service.id)}
                    onOpenAddons={props.onOpenAddons}
                    canRestart={canRestart}
                    canUseMailbox={hasMailGuide}
                    onAnswer={setAnswer}
                    onMailbox={() => setMailbox(true)}
                  />
                ))}
              </RowList>
            </>
          )}
          {services.length === 0 && (
            <FormBlock data-mail-none="">
              <EmptyState
                title={packs.isError ? undefined : t("walkthrough.mail.none_title")}
                text={
                  <span className={packs.isError ? "problem-note" : undefined} id="mail-none">
                    {packs.isError ? t("walkthrough.mail.load_failed") : unread ? t("walkthrough.mail.unread", { reason: unread }) : t("walkthrough.mail.none")}
                  </span>
                }
              >
                <Button icon="plus" aria-describedby="mail-none" onClick={() => mailAt(null)}>
                  {t("walkthrough.mail.connect_one")}
                </Button>
                {unread && (
                  <Button variant="quiet" disabled={asking} aria-describedby="mail-none" onClick={() => void askAgain()}>
                    {t("action.try_again")}
                  </Button>
                )}
              </EmptyState>
            </FormBlock>
          )}
          {restartNote}
          {/* The common mail services by name: the steps for an app password, then only an address and that password. With no
              account yet this is the quieter second choice inside the first-account card, folded. */}
          {services.length > 0 && (
            <details className="more-options" data-mailbox-choice="" open={mailbox} onToggle={(e) => setMailbox(e.currentTarget.open)}>
              <summary>{t("walkthrough.mail.mailbox_instead")}</summary>
              <MailServiceConnect {...mailboxForm} onPick={(id) => id === OTHER_MAILBOX && mailAt(null, "mailbox")} />
              <FormBlock>
                <Actions align="end">
                  <Button variant="quiet" onClick={() => mailAt(null)}>
                    {t("walkthrough.mail.other")}
                  </Button>
                </Actions>
              </FormBlock>
            </details>
          )}
        </div>
      )}
      {!any && services.length === 0 && <MailServiceConnect {...mailboxForm} onPick={(id) => id === OTHER_MAILBOX && mailAt(null, "mailbox")} />}
      <p className="hint" data-mail-kept="">
        {t("walkthrough.mail.kept")}
        {props.local ? ` ${t("walkthrough.mail.kept_delete")}` : ""}
      </p>
      {!any && !nothingYet && (
        <>
          <p className="hint" data-set-aside="">
            {t("walkthrough.mail.set_aside")}
          </p>
          {/* Nothing is connected, so there is no day of mail to estimate. */}
          <SortingSwitch estimate={false} folded />
        </>
      )}
    </div>
  );
}

/** Sign out of one account, on its row: asked about first, and the call is for that account only. */
function AccountSignOut(props: { item: SignIn; address: string }) {
  const { t } = useWords();
  const signOut = useSignOut();
  const [leaving, setLeaving] = useState(false);
  const { item } = props;
  const key = item.several ? ((item.accounts ?? []).find((a) => a.address === props.address)?.key ?? null) : null;
  const who = props.address || item.account || t("sign_in.account_unnamed");
  return (
    <>
      <Button variant="quiet" size="sm" aria-label={t("sign_in.sign_out_account", { account: who })} onClick={() => setLeaving(true)}>
        {t("sign_in.sign_out")}
      </Button>
      {leaving && (
        <SignOutConfirm
          label={item.label}
          account={who}
          acting={(item.accounts ?? []).some((a) => a.address === props.address && a.acting)}
          onCancel={() => setLeaving(false)}
          onConfirm={() => {
            setLeaving(false);
            void signOut({ name: item.name, service: item.label, key, account: who });
          }}
        />
      )}
    </>
  );
}

/** The id of the mail service pick list, which a refused download sends the cursor to. */
const MAIL_GUIDE_PICK = "mail-service-pick";

/** One service: what it reads, where it stands and the one button for the next thing to do. */
function ServiceRow(props: { service: Service; title: string; plain: boolean; panel?: boolean; onMailbox: () => void; signIns: SignIn[]; onOpenAddons: () => void; canRestart: boolean; canUseMailbox: boolean; onAnswer: (answer: SignInAnnounced | null) => void }) {
  const { t, tn } = useWords();
  const client = useQueryClient();
  const write = useWrite();
  const restart = useRestart();
  const { service } = props;
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [done, setDone] = useState(false);
  // A private download: its refusal says an access key would fix it, so the key is asked for here; once kept, Try again.
  const [needsKey, setNeedsKey] = useState(false);
  const [keySaved, setKeySaved] = useState(false);
  // The person's click on the one button is the say-so for the restart; after it the sign-in waits for their own click on
  // "Sign in to {service}", which opens its window (a window opened by the app itself is blocked as a pop-up).
  const [after, setAfter] = useState(false);
  // In the panel every service has its one button in the same place, beside its name: a sign-in draws its own there too.
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const base = `service-${service.id.replace(/[^A-Za-z0-9_-]/g, "-")}`;
  // Installing and turning on are one button; a row that has just done them says so until the restart.
  const state: ServiceState = done && (service.state === "not_installed" || service.state === "off") ? "restart" : service.state;

  // With a restart the app can make itself, one button adds the add-on and restarts; the sign-in is the next click.
  const oneClick = props.canRestart;
  useEffect(() => {
    if (after && (restart.phase === "refused" || restart.phase === "stuck")) setAfter(false);
  }, [after, restart.phase]);

  const connect = async () => {
    setBusy(true);
    setProblem("");
    setNeedsKey(false);
    setKeySaved(false);
    try {
      if (service.state === "not_installed") await api.installPack(service.id, true);
      // The settings as they are now, so a change made meanwhile is noticed rather than overwritten.
      const current = await freshSettings(client);
      const saved = await write(() => api.packOn(service.id, current.fingerprint), { also: ["packs", "status", "sign-ins", "watch"] });
      if (saved.applying) {
        // The app swaps itself in place: no restart to ask for, and the sign-in is the next click.
        setAfter(true);
        setDone(true);
        restart.begin(props.title);
      } else if (saved.needs_restart && props.canRestart && oneClick) {
        setAfter(true);
        setDone(true);
        void restart.now();
      } else if (saved.needs_restart) restart.offer();
      setDone(true);
    } catch (err) {
      setAfter(false);
      if (err instanceof ApiError && err.status === 409) void client.invalidateQueries({ queryKey: ["settings"] });
      if (err instanceof ApiError && err.needs === "read-token" && service.releaseHost) {
        // In plain words, with the key asked for here; the server's own sentence isn't shown.
        setNeedsKey(true);
        setProblem(t("walkthrough.mail.private"));
      } else setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setBusy(false);
    }
  };

  const reads = service.reads.map((kind) => t(`walkthrough.mail.reads.${kind}`)).join(t("walkthrough.mail.reads_join"));
  // The publisher and what it reaches are under "What it can access", with the number of keys it needs.
  const maker = service.maintainers ? t("app.name") : service.publisher;
  const reaches = [...(maker ? [t("walkthrough.mail.publisher", { publisher: maker })] : []), ...serviceReachLines(service.what.reaches, t, tn)];
  const oneLine = (state === "not_installed" && service.installable) || state === "off";
  // Once the person has signed in, the row says so and what is read, and offers no Sign in.
  const signedIn = state === "ready" && props.signIns.length > 0 && props.signIns.every((item) => item.status === "signed_in");
  return (
    <Row id={base} data-service={service.id} data-state={state} data-signed-in={signedIn ? "" : undefined} aria-labelledby={`${base}-name`} loop={false} title={props.title} titleId={`${base}-name`} meta={t("walkthrough.mail.reads_line", { reads })} actions={<>{state === "not_installed" && service.installable && (
            <Button variant="primary"
              disabled={busy || after}
              aria-label={busy || after ? undefined : t("walkthrough.mail.connect", { name: props.title })}
              aria-describedby={`${base}-state`}
              onClick={() => void connect()}
            >
              {busy || after ? t("walkthrough.mail.connecting") : t("walkthrough.mail.connect_short")}
            </Button>
          )}
          {state === "not_installed" && !service.installable && (
            <Button onClick={props.onOpenAddons}>
              {t("walkthrough.mail.get_it")}
            </Button>
          )}
          {state === "off" && (
            <Button variant="primary"
              disabled={busy || after}
              aria-label={busy || after ? undefined : t("walkthrough.mail.connect", { name: props.title })}
              aria-describedby={`${base}-state`}
              onClick={() => void connect()}
            >
              {busy || after ? t("walkthrough.mail.connecting") : t("walkthrough.mail.connect_short")}
            </Button>
          )}
          {state === "ready" && props.panel && props.signIns.length > 0 && <span ref={setSlot} className={styles.slot} />}</>}>
{service.summary && !props.plain && <p className="pack-summary">{service.summary}</p>}
<details className="more-options">
            <summary>{t("walkthrough.mail.reaches")}</summary>
            <ul className="plain-list">
              {reaches.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </details>
{/* Installing or turning on is one line and one button; the other states say where the service stands. */}
{oneLine ? (
            <p className="hint" id={`${base}-state`} data-needs-addon="">
              {t(oneClick ? "walkthrough.mail.signs_in" : "walkthrough.mail.signs_in_manual")}
            </p>
          ) : (
            <p className="hint" id={`${base}-state`}>
              {state === "problem" && service.reason
                ? t("walkthrough.mail.state.problem", { reason: service.reason })
                : signedIn
                  ? t("walkthrough.mail.state.signed_in", { reads })
                  : t(`walkthrough.mail.state.${state}`)}
            </p>
          )}
{problem && (
            <p className="problem-note" role="alert">
              {problem}
            </p>
          )}
{needsKey && service.releaseHost && (
            <>
              <ReadToken
                plain
                pack={{ id: service.id, name: service.name }}
                base={base}
                host={service.releaseHost}
                onSaved={() => {
                  setNeedsKey(false);
                  setProblem("");
                  setKeySaved(true);
                }}
              />
              {props.canUseMailbox && (
                <div>
                  <Button variant="quiet"
                    onClick={() => {
                      props.onMailbox();
                      window.setTimeout(() => document.getElementById(MAIL_GUIDE_PICK)?.focus(), 0);
                    }}
                  >
                    {t("walkthrough.mail.or_mailbox")}
                  </Button>
                </div>
              )}
            </>
          )}
{keySaved && (
            <div role="status">
              <p className="hint">{t("walkthrough.mail.key_saved")}</p>
              <Button variant="primary" disabled={busy} onClick={() => void connect()}>
                {t("action.try_again")}
              </Button>
            </div>
          )}
{state === "ready" &&
            props.signIns.map((item, i) => (
              <ServiceSignIn
                key={item.name}
                item={item}
                resumed={after && i === 0 ? props.title : undefined}
                hideAccounts={props.panel}
                slot={props.panel ? slot : undefined}
                onStarted={() => setAfter(false)}
                onAnswer={props.onAnswer}
              />
            ))}
</Row>
  );
}

/** What the screen says while the service's own window is open: where to finish, that this page carries on by itself, and the way
 * to stop waiting. */
function WaitingBanner(props: { onCancel: () => void; away?: boolean }) {
  const { t } = useWords();
  return (
    <div className="wait-banner" role="status" data-sign-in-waiting="">
      <Icon name="external" size={16} />
      <p>
        {props.away ? (
          <strong>{t("sign_in.window.away")}</strong>
        ) : (
          <>
            <strong>{t("sign_in.window.waiting_title")}</strong> {t("sign_in.window.waiting_rest")}
          </>
        )}
      </p>
      <Button size="sm" onClick={props.onCancel}>
        {t("action.cancel")}
      </Button>
    </div>
  );
}

/** Before the sign-in: whether the assistant may also send mail and change calendar entries there, in the words of the box in
 * Settings. Off until the person ticks it, with where to turn it on later. */
function MayAct(props: { checked: boolean; disabled: boolean; onChange: (on: boolean) => void }) {
  const { t } = useWords();
  const id = useId();
  return (
    <div data-may-act="">
      <label className="check-line" htmlFor={id}>
        <input id={id} type="checkbox" checked={props.checked} disabled={props.disabled} aria-describedby={`${id}-hint`} onChange={(e) => props.onChange(e.target.checked)} />
        <span>{t("acting.switch")}</span>
      </label>
      <p className="hint" id={`${id}-hint`}>
        {t(props.checked ? "walkthrough.mail.may_act.on" : "walkthrough.mail.may_act.off")}
      </p>
    </div>
  );
}

/** What came of the box, and what the person didn't allow on the service's page, by the name the service gives it. */
function ActAnswer(props: { answer: SignInAnnounced }) {
  const { t } = useWords();
  const { acting, lacks = [], again } = props.answer;
  const list = lacks.map((scope) => scope.split("/").pop() || scope).join(", ");
  const lines = [
    acting === "on" ? t("walkthrough.mail.may_act.is_on") : "",
    acting === "as_before" ? t("walkthrough.mail.may_act.as_before", { account: again ?? "" }) : "",
    acting === "off" ? t(list ? "walkthrough.mail.may_act.not_given" : "walkthrough.mail.may_act.not_kept", { list }) : "",
    acting !== "off" && list ? t("walkthrough.mail.not_allowed", { list }) : "",
  ].filter(Boolean);
  if (lines.length === 0) return null;
  return (
    <FormBlock>
      <p className="hint" role="status" data-act-answer={acting ?? ""}>
        {lines.join(" ")}
      </p>
    </FormBlock>
  );
}

/** A sign-in of a running service: where it stands, and the button that opens the service's own page in its own window.
 *  The screen says it is waiting, then how it went; a refusal shows the service's reason and Try again. Right after the
 *  restart a connection needed (`resumed`, the service's name), the button reads "Sign in to {service}" and holds the cursor:
 *  the window opens from the person's click. */
function ServiceSignIn(props: { item: SignIn; resumed?: string; hideAccounts?: boolean; /** Where the button stands, when it isn't under the words: null until that place is drawn. */ slot?: HTMLElement | null; onStarted?: () => void; onAnswer: (answer: SignInAnnounced | null) => void }) {
  const { t } = useWords();
  const client = useQueryClient();
  const { item } = props;
  const { start, cancel, phase, text, refreshed, answer, away } = useSignInWindow(item.name);
  // Whether the assistant may also send there, after each yes: off until the person ticks it, for the one account signed in next.
  const [mayAct, setMayAct] = useState(false);
  const [leaving, setLeaving] = useState<{ key: string | null; who: string } | null>(null);
  const signOut = useSignOut();
  const button = useRef<HTMLButtonElement>(null);
  const resumed = props.resumed && item.status !== "signed_in" ? props.resumed : undefined;
  useEffect(() => {
    if (resumed) button.current?.focus();
  }, [resumed]);
  const { onAnswer } = props;
  useEffect(() => {
    if (phase !== "done") return;
    setMayAct(false);
    onAnswer(answer);
    void refreshEverything(client);
  }, [phase, answer, onAnswer, client]);
  const signedIn = item.status === "signed_in";
  const several = Boolean(item.several);
  const signedAccounts = (item.accounts ?? []).filter((a) => a.status === "signed_in").map((a) => a.address);
  const again = item.status === "expired";
  // The one account that ran out: its sign-in is asked for by name, so it keeps the access it had.
  const ranOut = (item.accounts ?? []).filter((a) => a.status === "expired").map((a) => a.address);
  const only = again && ranOut.length === 1 ? (ranOut[0] ?? undefined) : undefined;
  // An account already signed in keeps its choice, so the box is only there for one that is still to come.
  const asks = !!item.can_act && several && !again;
  const begin = () => {
    props.onStarted?.();
    onAnswer(null);
    void start(only, asks && mayAct);
  };
  const busy = phase === "starting" || phase === "waiting";
  const retry = phase === "refused" || phase === "closed" || phase === "failed" || phase === "blocked";
  const placed = (one: ReactNode) => (props.slot === undefined ? <Actions align="end">{one}</Actions> : props.slot && createPortal(<InRowActions.Provider value>{one}</InRowActions.Provider>, props.slot));
  return (
    <div className="service-sign-in" data-sign-in={item.name}>
      {signedIn ? (
        <>
          {/* A service that names its accounts can be signed in to more than once (a personal and a work mail): each
              account is listed, and Add another account opens the service's own page again. */}
          {(props.hideAccounts ? [] : several && signedAccounts.length > 0 ? signedAccounts : [item.account]).map((address, i) => {
            const key = several ? ((item.accounts ?? []).find((a) => a.address === address)?.key ?? null) : null;
            const who = address ?? t("sign_in.account_unnamed");
            return (
              <p className="hint" key={address ?? `account-${i}`}>
                <Icon name="check" size={14} />{" "}
                {address ? t("walkthrough.mail.signed_in_as", { account: address }) : t("walkthrough.mail.signed_in")}{" "}
                <Button variant="quiet" size="sm" aria-label={t("sign_in.sign_out_account", { account: who })} onClick={() => setLeaving({ key, who })}>
                  {t("sign_in.sign_out")}
                </Button>
              </p>
            );
          })}
          {refreshed && (
            <p className="hint" role="status" data-refreshed="">
              {refreshed}
            </p>
          )}
          {leaving && (
            <SignOutConfirm
              label={item.label}
              account={leaving.who}
              acting={(item.accounts ?? []).some((a) => a.address === leaving.who && a.acting)}
              onCancel={() => setLeaving(null)}
              onConfirm={() => {
                const { key, who } = leaving;
                setLeaving(null);
                void signOut({ name: item.name, service: item.label, key, account: who });
              }}
            />
          )}
          {several && (
            <>
              {phase === "waiting" && <WaitingBanner onCancel={cancel} away={away} />}
              {text && (
                <p className="problem-note" role="alert">
                  {text}
                </p>
              )}
              {asks && phase !== "waiting" && <MayAct checked={mayAct} disabled={busy} onChange={setMayAct} />}
              {placed(
                <Button variant={props.slot === undefined ? "quiet" : "primary"}
                  disabled={busy || !item.ready}
                  aria-label={t("sign_in.add_account_named", { label: item.label })}
                  onClick={begin}
                >
                  {busy ? t("sign_in.working") : t("sign_in.add_account")}
                </Button>,
              )}
            </>
          )}
        </>
      ) : (
        <>
          {(item.allows ?? []).length > 0 && (
            <p className="hint">{t("walkthrough.mail.allows", { allows: (item.allows ?? []).join("; ") })}</p>
          )}
          {/* What the service's page will show that could stop somebody who wasn't told: the add-on says it, before the button. */}
          {item.app === "add-on" && item.app_note && phase === "idle" && <p className="hint" data-app-note="">{item.app_note}</p>}
          {resumed && phase === "idle" && (
            <p className="hint" role="status">
              {t("walkthrough.mail.resumed", { service: resumed })}
            </p>
          )}
          {phase === "waiting" && <WaitingBanner onCancel={cancel} away={away} />}
          {phase === "done" && (
            <p className="hint" role="status">
              {t("sign_in.window.done")}
            </p>
          )}
          {text && (
            <p className="problem-note" role="alert">
              {text}
            </p>
          )}
          {asks && phase !== "waiting" && phase !== "done" && <MayAct checked={mayAct} disabled={busy} onChange={setMayAct} />}
          {phase !== "waiting" && placed(
            <Button variant="primary"
              ref={button}
              disabled={busy}
              aria-label={resumed ? undefined : t(again ? "sign_in.sign_in_again_named" : "sign_in.sign_in_named", { label: item.label })}
              onClick={begin}
            >
              {busy
                ? t("sign_in.working")
                : retry
                  ? t("sign_in.window.try_again")
                  : resumed
                    ? t("walkthrough.mail.sign_in_to", { service: resumed })
                    : t(again ? "sign_in.sign_in_again" : "sign_in.sign_in")}
            </Button>,
          )}
        </>
      )}
    </div>
  );
}
