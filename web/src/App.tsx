// The app shell (design 7.1): one grid with the header across the top, the sidebar on the left (a bottom bar on a phone) and
// the content area, which is the only thing that changes when the view does. Every view is a link in the address's fragment.
import { onAskRequest } from "./lib/ask-request";
import { useQuery } from "@tanstack/react-query";
import { Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { NO_RECORD_ACTS, useAct } from "./lib/act";
import { aimPending } from "./lib/aim";
import { api, type S } from "./lib/api";
import { useBuildLabel } from "./lib/build-label";
import { onWhatsNewRequest } from "./lib/whats-new";
import { useShortcuts } from "./lib/keys";
import { ConnectionProvider } from "./lib/connection";
import { useLive } from "./lib/live";
import { ReadyMark } from "./lib/ready";
import { applyBrand } from "./lib/theme";
import { showNewLines } from "./lib/queue-hold";
import { backUndoes, useBackCloses } from "./lib/back-closes";
import { useKeepsPageInView } from "./lib/page-foot";
import { usePaneEscape } from "./lib/pane-escape";
import { behind, moved, openedFrom, settle, trackPlace } from "./lib/origin-place";
import { onRevealNote, preferControl, reveal, revealOrKeep } from "./lib/reveal";
import { setSideChoice, stored, useSides } from "./lib/sides";
import { useMediaQuery, useNarrow } from "./lib/media";
import { GoAskHost } from "./components/HoldAction";
import { RestartAnnouncer, RestartProvider, useRestart } from "./lib/restart";
import { useRestartWhat } from "./lib/restart-for";
import { useSignInReturn } from "./lib/sign-in-return";
import { problemText } from "./lib/problem";
import { useToasts } from "./lib/toasts";
import { useUpdateLooked } from "./lib/update-look";
import { EVENT_PAGE, canonical, entryAndDate, fromHash, movedTo, parseView, recordView, settingsView, guideView, toHash, viewHref, type SettingsSection, type View } from "./lib/views";
import { screenOf, type Screen } from "./lib/walkthrough";
import { backNameKey, wayBack } from "./lib/view-names";
import { useWords } from "./lib/wording";
import { Addons } from "./components/Addons";
import { Briefing } from "./components/Briefing";
import { Ask } from "./components/Ask";
import { CONVERSATION_KINDS } from "./components/RecordConversation";
import { SEARCH_FIELD } from "./components/SearchBox";
import { Feedback } from "./components/Feedback";
import { AlphaNumbers } from "./components/AlphaNumbers";
import { ReportProblem, type ToMakers } from "./components/ReportProblem";
import { FeedbackKinds } from "./components/FeedbackKinds";
import { OpenReportProvider, type OpenReport } from "./lib/open-report";
import { FollowUps } from "./components/FollowUps";
import { HandedNews } from "./components/HandedNews";
import { HandIn } from "./components/HandIn";
import { usePagePaste, type PastedThing } from "./lib/paste";
import { onPasteIt, type PasteIt } from "./lib/paste-it";
import { onHandInRequest, type HandInAbout } from "./lib/open-hand-in";
import { NotAvailable } from "./components/NotAvailable";
import { OpenedFrom } from "./ui/PageHeader";
import { NotFound } from "./ui/NotFound";
import { MissedOneProvider } from "./components/MissedOne";
import { Panel } from "./components/Panel";
import { restoreFocus } from "./components/ModalPanel";
import { type AddRequest } from "./components/Sources";
import { Today } from "./components/Today";
import { ShortcutHelp } from "./components/ShortcutHelp";
import { WhatsNew, WhatsNewWelcome } from "./components/WhatsNew";
import { WhatChanged } from "./components/WhatChanged";
import { DidScreen } from "./components/DidScreen";
import { BottomBar } from "./shell/BottomBar";
import { Header } from "./shell/Header";
import { SideControl } from "./shell/SideControl";
import { Sidebar, useSidebarMode } from "./shell/Sidebar";
import { useNeedsYouNotices } from "./components/NeedsYouNotices";
import shell from "./shell/Shell.module.css";
import { Button } from "./ui/Button";
import { BannerFallback, BannerHome } from "./ui/BannerSlot";
import { placeAfterSetup, useSetupLeft } from "./lib/setup-next";
import { useServedVersion } from "./lib/update-ready";
import { ScreenBoundary } from "./ui/PartBoundary";
import { Skeleton } from "./ui/Skeleton";
import { lazyScreen } from "./lib/lazy-screen";

// Each main screen is its own chunk, loaded on first visit. The shell and Today are in the first load, and so are the
// screens Today's own detail already draws (Follow-ups, What changed, Add-ons, panels), which share their code with it.
const AiCompare = lazyScreen(() => import("./components/AiCompare"), "AiCompare");
const Files = lazyScreen(() => import("./components/Files"), "Files");
const Notes = lazyScreen(() => import("./components/Notes"), "Notes");
const OpenItems = lazyScreen(() => import("./components/OpenItems"), "OpenItems");
const Handover = lazyScreen(() => import("./components/Handover"), "Handover");
const Schedule = lazyScreen(() => import("./components/Schedule"), "Schedule");
const Quality = lazyScreen(() => import("./components/Quality"), "Quality");
const Knowledge = lazyScreen(() => import("./components/Knowledge"), "Knowledge");
const People = lazyScreen(() => import("./components/People"), "People");
const ProjectsOrPersonal = lazyScreen(() => import("./components/Projects"), "ProjectsOrPersonal");
const ConnectedEventPage = lazyScreen(() => import("./components/ConnectedEventPage"), "ConnectedEventPage");
const RecordPage = lazyScreen(() => import("./components/RecordPage"), "RecordPage");
const RuleReview = lazyScreen(() => import("./components/RuleReview"), "RuleReview");
const SeriesPage = lazyScreen(() => import("./components/SeriesPage"), "SeriesPage");
const loadSettings = () => import("./components/Settings");
const Settings = lazyScreen(loadSettings, "Settings");
const SettingsFrame = lazyScreen(loadSettings, "SettingsFrame");
const Sources = lazyScreen(() => import("./components/Sources"), "Sources");
const StyleGuide = lazyScreen(() => import("./components/StyleGuide"), "StyleGuide");
const Guide = lazyScreen(() => import("./components/Guide"), "Guide");
const Stages = lazyScreen(() => import("./components/Stages"), "Stages");
const Handled = lazyScreen(() => import("./components/Handled"), "Handled");
const SinceYesterday = lazyScreen(() => import("./components/SinceYesterday"), "SinceYesterday");
const Walkthrough = lazyScreen(() => import("./components/Walkthrough"), "Walkthrough");
export function App(props: { rc: S["RuntimeConfig"] }) {
  const live = useLive();
  // What the app is called is read again after any saved change, so a new name shows in the header at once, with no reload.
  const fresh = useQuery({ queryKey: ["runtime-config"], queryFn: api.runtimeConfig, initialData: props.rc, staleTime: Infinity });
  // A new accent color shows at once, with no reload: the page's brand colors follow what is saved.
  useServedVersion(fresh.data.version);
  const brand = fresh.data.brand_color;
  useEffect(() => applyBrand(brand), [brand]);
  return (
    <RestartProvider hellos={live.hellos}>
      <MissedOneProvider>
        <ConnectionProvider live={live}>
          <Shell rc={fresh.data} live={live} />
        </ConnectionProvider>
      </MissedOneProvider>
    </RestartProvider>
  );
}

/** The style guide is for development and workspaces of made-up data only. */
const styleGuideShown = (rc: S["RuntimeConfig"]) => rc.demo || import.meta.env.DEV;

/** The first visible element that matches, so a control that exists twice (a field and an icon) is found where it shows. */
/** The search key: the cursor goes to the search field that is showing. */
function focusSearch() {
  visible(`[${SEARCH_FIELD}]`)?.focus();
}

function visible(selector: string): HTMLElement | null {
  const all = Array.from(document.querySelectorAll<HTMLElement>(selector));
  return all.find((el) => el.getClientRects().length > 0) ?? all[0] ?? null;
}

/** The width from which Ask is a pane beside the content rather than a dialog over it. */
const ASK_PANE_QUERY = "(min-width: 1024px)";

function Shell(props: { rc: S["RuntimeConfig"]; live: ReturnType<typeof useLive> }) {
  const { rc, live } = props;
  const buildLabel = useBuildLabel();
  const { t } = useWords();
  const { undoLast, push } = useToasts();
  const handedBack = useSignInReturn();
  useNeedsYouNotices(rc.browser_notices);
  const narrow = useNarrow(rc.narrow_below_px);
  // From the desktop width Ask is a pane at the right edge beside the content; below it, a dialog (design 7.13).
  const wide = useMediaQuery(ASK_PANE_QUERY);
  const sidebar = useSidebarMode();
  const [handIn, setHandIn] = useState(false);
  // Paste it, from a part that couldn't be read: Hand in opens on the same project with a line naming the part.
  const [pasteIt, setPasteIt] = useState<PasteIt | null>(null);
  useEffect(
    () =>
      onPasteIt((request) => {
        setPasteIt(request);
        setHandIn(true);
      }),
    [],
  );
  // An empty page that says how things get there starts it: Hand in opens, on the project the page is about when it names one.
  const [handInAbout, setHandInAbout] = useState<HandInAbout | null>(null);
  useEffect(
    () =>
      onHandInRequest((about) => {
        setHandInAbout(about);
        setHandIn(true);
      }),
    [],
  );
  // A paste outside any field: Hand in opens on it, with the words as a source and any files staged.
  const [pagePaste, setPagePaste] = useState<PastedThing | null>(null);
  usePagePaste((pasted) => {
    setPagePaste(pasted);
    setHandIn(true);
  }, !handIn);
  const [help, setHelp] = useState(false);
  const [feedback, setFeedback] = useState(false);
  const [kinds, setKinds] = useState(false);
  // The form to the makers: what is being sent, and the words it starts with (the alpha numbers a person shares, a drafted report).
  const [report, setReport] = useState<{ kind: ToMakers; words?: string } | null>(null);
  const [alpha, setAlpha] = useState(false);
  // What's new: the versions on the page while it is open. Seen once it opens, so it keeps its own copy of what it shows.
  const { data: news, refetch: readNews } = useQuery({ queryKey: ["whats-new"], queryFn: api.whatsNew });
  const [highlights, setHighlights] = useState<{ releases: S["WhatsNewRelease"][]; from: "help" | "today" } | null>(null);
  const act = useAct();
  const openWhatsNew = (from: "help" | "today", look = news) => {
    if (!look?.all.length) return;
    setHighlights({ releases: from === "today" && look.show.length ? look.show : look.all, from });
    // If this can't be kept the line on Today stays, and the page opens again the next time Today does.
    if (look.show.length) void act(() => api.whatsNewSeen(), undefined, () => undefined, NO_RECORD_ACTS.sawWhatsNew);
  };
  const openFromLine = useRef<() => Promise<void>>(async () => undefined);
  openFromLine.current = async () => {
    if (news) return openWhatsNew("today");
    // The line stands but the highlights couldn't be read when Today opened: they are read again now.
    const again = await readNews();
    if (again.data) openWhatsNew("today", again.data);
    else push({ message: problemText(again.error, t), tone: "warn" });
  };
  useEffect(() => onWhatsNewRequest(() => void openFromLine.current()), []);
  const fromHelp = news?.all.length ? () => openWhatsNew("help") : undefined;
  // The Ask box, with the question it opens on when a screen suggests one.
  const [ask, setAsk] = useState<{ question?: string; /** Enter was pressed on the question: it is sent as Ask opens. */ send?: boolean; reveal?: string; from?: S["RecordRef"] | null; n?: number } | null>(null);
  // A screen that offers a fix opens Ask with the request already written; the person sends or changes it.
  useEffect(() => onAskRequest((question) => setAsk({ question, n: Date.now() })), []);
  const [view, setView] = useView();
  useUpdateLooked(() => setView("today"));
  // The setup walkthrough opens at a screen when a line elsewhere sends the person to a step.
  const [guideAt, setGuideAt] = useState<{ screen: Screen; n: number } | null>(null);
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  const focusFirstGo = useFocusFirstGo();
  // Sources opens on the form that adds one when Today or a sign-in sends the person there.
  const [addSource, setAddSource] = useState<AddRequest | null>(null);
  // Settings opens on the form that adds an AI account when a Today line sends the person there.
  const [addAccount, setAddAccount] = useState<number | null>(null);
  // A screen that puts focus somewhere of its own on opening (a step's heading, a form) keeps it.
  const ownFocus = useRef(false);
  // Set when the walkthrough sent the person to another screen: that screen then offers the way back to the step.
  const [fromSetup, setFromSetup] = useState(false);
  const leaveSetup = (go: () => void) => () => {
    setFromSetup(true);
    go();
  };
  const openAddSource = (plugin: string | null = null, services = false) => {
    ownFocus.current = true;
    setAddSource({ plugin, n: Date.now(), services });
    setView(settingsView("connections"));
  };
  const setupLeft = useSetupLeft();
  const statusNow = useQuery({ queryKey: ["status"], queryFn: api.status });
  // The setup walkthrough, at a step when one is named. Once setup is finished nothing leads back to it: a step opens the place where
  // what it does is done on its own. An account that needs a look is always looked at where the accounts are.
  const openGuide = (step?: string) => {
    const ai = step === "ai" ? statusNow.data?.ai.state : undefined;
    if (step && (!setupLeft || ai === "untested" || ai === "failing")) {
      // With no account at all, the form that adds one is open there.
      if (ai === "not_set_up" || ai === "stand_in") setAddAccount(Date.now());
      return setView(placeAfterSetup(step));
    }
    // The walkthrough puts focus on its own heading.
    ownFocus.current = true;
    const screen = step && setup.data ? screenOf(setup.data.steps, step) : null;
    setGuideAt(screen ? { screen, n: Date.now() } : null);
    setView("setup");
  };
  // Where a record's page goes back to: the screen it was opened from.
  const origin = useRef<View | null>(null);
  // Whether the person has anything beside Personal: the way back from a page names only what their menu holds.
  const sides = useSides();
  const openRecord = (kind: string, id: string) => {
    // A setting found by the header's search opens the page of Settings that holds it.
    if (kind === "setting") return setView(settingsView(id as SettingsSection));
    // A section of the user guide found by the search opens the guide there.
    if (kind === "guide") return setView(guideView(id));
    setView(recordView(kind, id));
  };
  // Where a record's page goes back to is the screen it was reached from, however it was reached (a link, a button, the menu); the
  // place the person left there (its row, scroll and control) is kept for the way back.
  const arrivedAt = useRef(view);
  if (arrivedAt.current !== view) {
    moved(arrivedAt.current, view);
    if (parseView(view).type === "record") origin.current = (behind((v) => parseView(v as View).type !== "record")?.view as View | undefined) ?? null;
    arrivedAt.current = view;
  }
  const opened = parseView(view);
  // A page opened for one date of a repeating entry names the date after the entry's id.
  const dated = opened.type === "record" && opened.kind === "event" ? entryAndDate(opened.id) : null;
  const shown = dated && opened.type === "record" ? { ...opened, id: dated.id } : opened;
  // The record page showing is where an Ask started from the search field says it was opened from.
  const askFrom: S["RecordRef"] | null = shown.type === "record" && CONVERSATION_KINDS.has(shown.kind) ? { kind: shown.kind, id: shown.id } : null;
  // The grid of what each account can do belongs to Settings, so Settings stays marked in the navigation.
  // A page of an event the calendar holds belongs to the screen it was opened from; the rules to look over belong to Knowledge.
  const navRaw: View =
    view === "settings/ai-compare" || (shown.type === "core" && shown.view === "settings")
      ? "settings"
      : shown.type === "record" && shown.kind === EVENT_PAGE
        ? (origin.current ?? "today")
        : view === "records/rules-review"
          ? "records/knowledge"
          : // A person's page and an organization's belong to People, so that entry stays marked, even when the page is gone.
            shown.type === "record" && (shown.kind === "person" || shown.kind === "organization")
            ? "records/people"
            : view;
  // The briefing is read from Today, so Today stays marked while it is open, and while a page opened from it is.
  // What the assistant did is one menu entry with three tabs, so it stays marked on each of them.
  const navView: View = navRaw === "briefing" || navRaw.startsWith("briefing/") ? "today" : navRaw === "work/since" || navRaw === "work/handled" ? "work/changed" : navRaw;
  const inWalkthrough = shown.type === "core" && shown.view === "setup";
  // Setup has no menu to send feedback from: the page says so, so a general failure message there leaves the menu out.
  useEffect(() => {
    document.documentElement.toggleAttribute("data-setup", inWalkthrough);
    return () => document.documentElement.removeAttribute("data-setup");
  }, [inWalkthrough]);
  // A new workspace's first visit opens the walkthrough by itself, once: the server says whether it should (it has not
  // been closed or finished, and setup is not done). A person who arrives at another screen, or has already opened
  // something on Today (the hand-in box, Ask, help or feedback), is not taken from it, so nothing they typed is lost.
  // An address that names Today (#today) is the person asking for Today: setup never takes them from it, whether the
  // address named it when the page opened or the person went there while setup was still being read.
  const named = () => window.location.hash.replace(/^#\/?/, "") !== "";
  const addressNamedAView = useRef(named());
  const autoOpened = useRef(false);
  // While the walkthrough may still open by itself, a first visit draws a loading shape until setup is read, not Today:
  // a new workspace's first screen is the welcome, with no start screen shown before it. A failed read draws Today at
  // once, and a workspace whose walkthrough was closed or finished draws Today with no wait.
  const [chosen, setChosen] = useState(false);
  const holding = rc.walkthrough_may_open && !chosen && !setup.isError && shown.type === "core" && shown.view === "today" && !addressNamedAView.current;
  useEffect(() => {
    if (autoOpened.current || !setup.data) return;
    autoOpened.current = true;
    setChosen(true);
    const busy = handIn || ask !== null || help || feedback || report !== null;
    if (setup.data.walkthrough?.open && shown.type === "core" && shown.view === "today" && !busy && !addressNamedAView.current && !named()) setView("setup");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [setup.data]);
  const handlers = useMemo(
    () => ({ undo: undoLast, hand_in: () => setHandIn(true), ask: focusSearch, help: () => setHelp(true), show_new: showNewLines }),
    [undoLast],
  );
  const keys = rc.shortcuts;
  useShortcuts(keys, handlers);
  // The tab says whose workspace it is and what the app is called, from the wording sheet, so the product's name shows there.
  useEffect(() => {
    document.title = t("app.tab_title", { workspace: rc.workspace_name, app: t("app.name") });
  }, [rc.workspace_name, t]);

  // After going to another view (not on the first load), focus moves to the new view's heading.
  const first = useRef(true);
  const viewNow = useRef(view);
  viewNow.current = view;
  // A reveal that could not open its target says why: a side that holds it is offered by name (never All), a closed one is said
  // in words with nothing from it.
  useEffect(
    () =>
      onRevealNote((note) => {
        if (note.hidden) {
          const { side, name } = note.hidden;
          const named = name ?? side;
          // What the person was on when the offer came: Back after taking it puts the side, the scroll and the cursor back.
          const opener = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : null;
          const scroll = window.scrollY;
          const openerKey = opener?.dataset.key;
          const selectedLine = (opener?.closest<HTMLElement>("[data-line-key]") ?? document.querySelector<HTMLElement>("[data-line-key][data-selected]"))?.dataset.lineKey;
          push({
            message: t("reveal.hidden_on_side", { side: named }),
            key: "reveal-hidden",
            action: {
              label: t("reveal.show_side", { side: named }),
              run: () => {
                const before = stored();
                setSideChoice(side);
                backUndoes(() => {
                  setSideChoice(before);
                  // The line that was selected comes back selected once its side is showing again.
                  if (selectedLine) {
                    // The control the person was on takes the cursor when the line is drawn again, however late that is.
                    preferControl(openerKey ?? null);
                    window.setTimeout(() => reveal("line", selectedLine), 0);
                  }
                  window.setTimeout(() => window.requestAnimationFrame(() => {
                    window.scrollTo?.(0, scroll);
                    // The control the person was on is drawn again with its line when the side returns: the same control of that line
                    // takes the cursor, else the line.
                    const row = selectedLine ? document.querySelector<HTMLElement>(`[data-line-key="${CSS.escape(selectedLine)}"]`) : null;
                    const again = openerKey && row ? row.querySelector<HTMLElement>(`[data-key="${CSS.escape(openerKey)}"]`) : null;
                    const back = opener?.isConnected ? opener : (again ?? row);
                    // Only from nothing or from the line itself: a cursor the person has moved on is theirs.
                    const at = document.activeElement;
                    const free = !at || at === document.body || at.tagName === "MAIN" || at === row;
                    if (free) back?.focus({ preventScroll: true });
                  }), 60);
                });
                window.setTimeout(() => reveal(note.type, note.id), 0);
              },
            },
          });
        } else if (note.closed) push({ message: t(`reveal.closed.${note.closed}`), key: "reveal-closed", tone: "warn" });
      }),
    [push, t],
  );
  // What a place that could not be restored tells the person.
  const say = useRef<(key: string) => void>(() => undefined);
  say.current = (key) => push({ message: t(key) });
  useEffect(() => trackPlace(() => viewNow.current), []);
  useKeepsPageInView();
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    // A link that names the exact place to go (an account row, a limit, a line) takes the cursor there itself.
    if (aimPending()) return;
    // The guide opened at a section scrolls to it and puts the cursor on its heading itself.
    const opened = parseView(view);
    if (opened.type === "core" && opened.view === "guide" && opened.guideSection) return;
    window.scrollTo?.(0, 0);
    // Coming back to where something was opened from: the side, the row, the scroll and the control used are put back; the
    // heading takes the cursor only when the row is gone (and the person is told).
    const focusHeading = () => {
      const heading = document.querySelector<HTMLElement>("main h1");
      if (!heading) return;
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    };
    const stopRestoring = settle(focusHeading, () => say.current("place.row_gone"));
    if (stopRestoring) return stopRestoring;
    // Settings and Handled for you put the cursor in their first field themselves; Connections and Add-ons, which sit in
    // Settings' frame, take it on their own heading (the frame's title is the same on every page of Settings).
    const now = parseView(view);
    const ownScreen = now.type === "core" && now.view === "settings" && (now.section === "connections" || now.section === "addons");
    if (now.type === "core" && !ownScreen && (now.view === "settings" || now.view === "work/handled")) {
      ownFocus.current = false;
      return;
    }
    if (ownFocus.current) {
      ownFocus.current = false;
      return;
    }
    const selector = ownScreen || (now.type === "core" && now.view === "settings/ai-compare") ? "main [data-section-heading]" : "main h1";
    const take = (heading: HTMLElement) => {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    };
    const heading = document.querySelector<HTMLElement>(selector);
    if (heading) {
      take(heading);
      return;
    }
    // A screen that is still loading has no heading yet: the cursor goes to it when it appears, unless the person has
    // already put the cursor somewhere else in the page (it may still be on the link that opened the screen), and stops
    // waiting after a few seconds.
    const main = document.getElementById("main");
    const openedFrom = document.activeElement;
    if (!main || typeof MutationObserver === "undefined") return;
    const watcher = new MutationObserver(() => {
      const found = document.querySelector<HTMLElement>(selector);
      if (!found) return;
      watcher.disconnect();
      const at = document.activeElement;
      if (!at || at === document.body || at === main || at === openedFrom) take(found);
    });
    watcher.observe(main, { childList: true, subtree: true });
    const stop = window.setTimeout(() => watcher.disconnect(), 5000);
    return () => {
      watcher.disconnect();
      window.clearTimeout(stop);
    };
  }, [view]);

  const restart = useRestart();
  const what = useRestartWhat();
  const restartNow = useRef(restart.now);
  restartNow.current = restart.now;
  // A change that needs a restart says so with a toast that holds the button; the status chip keeps it afterwards.
  useEffect(() => {
    if (restart.phase !== "asking") return;
    push({ message: t("restart.toast"), action: { label: t("restart.now"), run: () => restartNow.current() }, yields: true });
  }, [restart.phase, push, t]);

  // The one way back from a record's page: the screen it was opened from, named; opened directly, the page's own list.
  const backOf = (kind: string, id: string) => {
    const back = wayBack(origin.current, kind, id, sides);
    return { onBack: () => setView(back.view), backView: back.view, backLabel: t(back.key) };
  };
  // The way back from any other screen a button or a link on another page opened: that page, by its name in the menu or its own title.
  const from = shown.type === "record" || (shown.type === "core" && (shown.view === "today" || shown.view === "not-here")) ? null : openedFrom();
  const fromKey = from && backNameKey(from.view as View, sides);
  const fromName = fromKey ? t(fromKey) : (from?.title ?? t("nav.home"));
  const screenBack = from ? { label: fromName, name: t("record.back_named", { where: fromName }), href: viewHref(from.view as View), onClick: () => setView(from.view as View) } : null;
  const body = (() => {
    if (shown.type === "panel") return <Panel key={shown.name} name={shown.name} onOpenRecord={openRecord} />;
    if (shown.type === "record" && shown.kind === "series") {
      return <SeriesPage key={shown.id} id={shown.id} {...backOf(shown.kind, shown.id)} />;
    }
    // A connected calendar's event the app keeps no entry for has a read-only page of its own, not a record.
    if (shown.type === "record" && shown.kind === EVENT_PAGE) {
      return <ConnectedEventPage key={shown.id} id={shown.id} {...backOf(shown.kind, shown.id)} />;
    }
    if (shown.type === "record") {
      return (
        <RecordPage
          key={`${shown.kind}:${shown.id}:${dated?.occurrence ?? ""}`}
          kind={shown.kind}
          id={shown.id}
          occurrence={dated?.occurrence}
          {...backOf(shown.kind, shown.id)}
        />
      );
    }
    // A screen reached from Settings keeps the Settings side bar, so every other section is one choice away.
    const framed = (under: SettingsSection | undefined, body: ReactNode, subpage = false) => (
      <SettingsFrame under={under} subpage={subpage} choose={(section) => setView(settingsView(section))}>
        {body}
      </SettingsFrame>
    );
    switch (shown.view) {
      case "today":
        return (
          <Today
            workspace={rc.workspace_name}
            onView={setView}
            onAddSource={() => openAddSource(null, true)}
            onOpenRecord={openRecord}
            onOpenGuide={openGuide}
            onHandIn={() => setHandIn(true)}
            onOpenAnswer={(reveal) => setAsk({ reveal })}
            onAddAccount={() => {
              setAddAccount(Date.now());
              setView(settingsView("ai"));
            }}
          />
        );
      case "briefing":
        return (
          <Briefing
            form={shown.briefingForm ?? null}
            onBack={() => setView("today")}
            onOpenRecord={openRecord}
            onOpenView={setView}
            onOpenLine={(key) => {
              // A proposal or a decision is dealt with on Today's own line: Today opens with that line open.
              revealOrKeep("line", key);
              setView("today");
            }}
          />
        );
      case "schedule":
        return <Schedule />;
      case "work/changed":
        return (
          <DidScreen current="work/changed">
            <WhatChanged onOpenGuide={openGuide} />
          </DidScreen>
        );
      case "work/since":
        return (
          <DidScreen current="work/since">
            <SinceYesterday onOpenRecord={openRecord} />
          </DidScreen>
        );
      case "work/handled":
        return (
          <DidScreen current="work/handled">
            <Handled />
          </DidScreen>
        );
      case "work/followups":
        return <FollowUps />;
      case "work/open":
        return <OpenItems />;
      case "work/stages":
        return <Stages />;
      case "records/projects":
        return <ProjectsOrPersonal {...backOf("project", sides.personal ?? "")} />;
      case "records/people":
        return <People />;
      case "records/files":
        return <Files />;
      case "records/notes":
        return <Notes onHandIn={() => setHandIn(true)} />;
      case "records/knowledge":
        return <Knowledge onOpenReview={() => setView("records/rules-review")} />;
      case "records/rules-review":
        return <RuleReview onBack={() => setView("records/knowledge")} />;
      case "setup":
        return null;
      case "settings":
        // Connections and Add-ons are sections of Settings: each shows its own screen beside the Settings side bar.
        if (shown.section === "connections") {
          return framed(
            "connections",
            <Sources
              onAsk={(question) => setAsk({ question })}
              add={addSource}
              onAddOpened={() => setAddSource(null)}
              onOpenAddons={() => setView(settingsView("addons"))}
              onOpenLinks={() => setView(settingsView("links"))}
            />,
          );
        }
        if (shown.section === "addons") return framed("addons", <Addons />);
        return (
          <Settings
            onOpenGuide={openGuide}
            onChooseSource={openAddSource}
            onOpenKnowledge={() => setView("records/knowledge")}
            onOpenPeople={() => setView("records/people")}
            onOpenAddons={() => setView(settingsView("addons"))}
            onHandIn={() => setHandIn(true)}
            onOpenCompare={() => setView("settings/ai-compare")}
            section={shown.section}
            onSection={(section) => setView(settingsView(section))}
            addAccount={addAccount}
            onAddAccountOpened={() => setAddAccount(null)}
          />
        );
      case "settings/ai-compare":
        return framed(
          "ai",
          <AiCompare
            onBack={() => setView(settingsView("ai"))}
            onAdd={() => {
              setAddAccount(Date.now());
              setView(settingsView("ai"));
            }}
          />,
          true,
        );
      case "handover":
        return <Handover onBack={() => setView("today")} />;
      case "quality":
        return <Quality onBack={() => setView("today")} />;
      case "guide":
        return <Guide section={shown.type === "core" ? shown.guideSection : undefined} onBack={() => setView("today")} />;
      case "styleguide":
        return styleGuideShown(rc) ? <StyleGuide /> : <NotAvailable title={t("nav.styleguide")} onBack={() => setView("today")} />;
      case "not-here":
        return <NotFound back={{ label: t("nav.home"), name: t("record.back_named", { where: t("nav.home") }), onClick: () => setView("today"), href: viewHref("today") }} />;
      default:
        return null;
    }
  })();

  const askPane = ask !== null && wide && !narrow && !inWalkthrough;
  // The browser's Back closes Ask, in the pane and in the dialog alike, and stays on the screen.
  useBackCloses(ask !== null, () => {
    setAsk(null);
    restoreFocus(() => visible(`[${SEARCH_FIELD}], [data-ask-button]`));
  });
  // Escape from the screen beside the pane closes it too, and leaves the cursor on the screen.
  usePaneEscape(askPane, "[data-ask-pane]", () => setAsk(null));
  const overlays = (
    <>
      <RestartAnnouncer what={what} />
      <GoAskHost />
      <HandedNews />
      {ask && !askPane && (
        <Ask
          key={ask.n}
          initial={ask.question}
          send={ask.send}
          reveal={ask.reveal}
          from={ask.from}
          onOpenRecord={openRecord}
          feedbackTo={rc.feedback_to}
          onClose={() => {
            setAsk(null);
            restoreFocus(() => visible(`[${SEARCH_FIELD}], [data-ask-button]`));
          }}
        />
      )}
      {kinds && (
        <FeedbackKinds
          onClose={() => setKinds(false)}
          onComment={() => (rc.report_enabled ? setReport({ kind: "comment" }) : setFeedback(true))}
          onProblem={rc.report_enabled ? () => setReport({ kind: "problem" }) : undefined}
        />
      )}
      {feedback && (
        <Feedback
          view={view}
          version={rc.version}
          to={rc.feedback_to}
          onClose={() => {
            setFeedback(false);
            restoreFocus(() => visible("[data-feedback-button]"));
          }}
        />
      )}
      {alpha && (
        <AlphaNumbers
          onClose={() => {
            setAlpha(false);
            restoreFocus(() => visible("[data-feedback-button]"));
          }}
          onShare={
            rc.report_enabled
              ? (words) => {
                  setAlpha(false);
                  setReport({ kind: "numbers", words });
                }
              : undefined
          }
        />
      )}
      {report && (
        <ReportProblem
          kind={report.kind}
          initialWords={report.words}
          onClose={() => {
            setReport(null);
            restoreFocus(() => visible("[data-feedback-button]"));
          }}
        />
      )}
      {highlights && (
        <WhatsNew
          releases={highlights.releases}
          page={news?.page}
          onClose={() => {
            setHighlights(null);
            restoreFocus(() => {
              if (highlights.from === "help") return visible("[data-feedback-button]");
              const heading = document.querySelector<HTMLElement>("main h1");
              if (heading) heading.tabIndex = -1;
              return heading;
            });
          }}
        />
      )}
      <ShortcutHelp open={help} onClose={() => setHelp(false)} keys={keys} />
    </>
  );
  if (holding) return <Skeleton shape="form" rows={3} />;
  if (inWalkthrough) {
    if (fromSetup) setFromSetup(false);
    return (
      <>
        <Suspense fallback={<Skeleton shape="form" rows={3} />}>
          <Walkthrough
            at={guideAt}
            onOpenPeople={leaveSetup(() => setView("records/people"))}
            onOpenAddons={leaveSetup(() => setView(settingsView("addons")))}
            // The box opens over the setup guide, which stays where it was: handing something in is not leaving setup.
            onHandIn={() => setHandIn(true)}
            onDone={() => {
              setView("today");
              focusFirstGo();
            }}
          />
          <ReadyMark />
        </Suspense>
        {handIn && (
          <HandIn
            preset={pasteIt}
            paste={pagePaste}
            about={handInAbout}
            onClose={() => {
              setHandIn(false);
              setPasteIt(null);
              setPagePaste(null);
              setHandInAbout(null);
            }}
          />
        )}
        {overlays}
      </>
    );
  }

  const skip = (event: React.MouseEvent) => {
    event.preventDefault();
    document.getElementById("main")?.focus();
  };
  const openFeedback = () => setKinds(true);
  const openAlpha = () => setAlpha(true);
  const openReportWith: OpenReport | undefined = rc.report_enabled
    ? (words) => setReport({ kind: "problem", words })
    : undefined;
  return (
    <OpenReportProvider value={openReportWith}>
      <a href="#main" className="skip" onClick={skip}>
        {t("app.skip")}
      </a>
      <div className={[shell.app, sidebar.expanded ? "" : shell.rail].filter(Boolean).join(" ")} data-nav={sidebar.expanded ? "full" : "rail"}>
        <Header
          rc={rc}
          live={live}
          screen={view}
          narrow={narrow}
          shortcuts={keys}
          onHandIn={() => setHandIn(true)}
          onOpenRecord={openRecord}
          onAsk={(question, from, send) => setAsk({ ...(question ? { question } : {}), ...(from ? { from } : {}), ...(send ? { send, n: Date.now() } : {}) })}
          askFrom={askFrom}
          onHelp={() => setHelp(true)}
          onFeedback={openFeedback}
          onWhatsNew={fromHelp}
          onAlpha={openAlpha}
          onOpenGuide={openGuide}
          onOpenQuality={() => setView("quality")}
          onOpenSettings={() => setView("settings")}
        />
        {!narrow && <Sidebar current={navView} expanded={sidebar.expanded} onToggle={sidebar.toggle} />}
        <BannerHome>
        <main id="main" className={shell.main} tabIndex={-1}>
          {/* On a phone the header has no room for "Filter by side": it is a strip of its own at the top of the page. */}
          {narrow && <SideControl strip />}
          {fromSetup && setupLeft && (
            <p className={shell.backToSetup} data-back-to-setup="">
              <Button
                onClick={() => {
                  setFromSetup(false);
                  openGuide();
                }}
              >
                {t("app.back_to_setup")}
              </Button>
            </p>
          )}
          {handedBack && (
            <div className={shell.backToSetup} role="status" data-sign-in-handed-back="">
              <p>
                {handedBack.message} {t("sign_in.return.close_note")}
              </p>
              <Button onClick={handedBack.dismiss}>{t("sign_in.return.keep_here")}</Button>
            </div>
          )}
          <BannerFallback />
          {handIn && (
          <HandIn
            preset={pasteIt}
            paste={pagePaste}
            about={handInAbout}
            onClose={() => {
              setHandIn(false);
              setPasteIt(null);
              setPagePaste(null);
              setHandInAbout(null);
            }}
          />
        )}
          <ScreenBoundary key={toHash(view)}>
            <Suspense fallback={<Skeleton shape="form" rows={3} />}>
              <OpenedFrom.Provider value={screenBack}>{body}</OpenedFrom.Provider>
              <ReadyMark />
            </Suspense>
          </ScreenBoundary>
        </main>
        </BannerHome>
        {askPane && (
          <Ask
            pane
            key={ask?.n}
            initial={ask?.question}
            send={ask?.send}
            reveal={ask?.reveal}
            from={ask?.from}
            onOpenRecord={openRecord}
            feedbackTo={rc.feedback_to}
            onClose={() => {
              setAsk(null);
              restoreFocus(() => visible(`[${SEARCH_FIELD}], [data-ask-button]`));
            }}
          />
        )}
      </div>
      {narrow && (
        <BottomBar
          current={navView}
          version={buildLabel(rc)}
          onHandIn={() => setHandIn(true)}
          onOpenRecord={openRecord}
          onAsk={(question) => setAsk(question ? { question } : {})}
          onHelp={() => setHelp(true)}
          onFeedback={openFeedback}
          onWhatsNew={fromHelp}
          onAlpha={openAlpha}
          onOpenGuide={() => openGuide()}
        />
      )}
      {overlays}
      {shown.type === "core" && shown.view === "today" && (
        <WhatsNewWelcome
          busy={handIn || ask !== null || help || feedback || kinds || alpha || report !== null || highlights !== null || handedBack !== null}
          onOpen={() => openWhatsNew("today")}
        />
      )}
    </OpenReportProvider>
  );
}

export type { View } from "./lib/views";

/** Which view is showing, kept in the address's #fragment so a refresh, the back button and a bookmark all keep it. */
function useView(): [View, (v: View) => void] {
  const [view, setViewState] = useState<View>(() => settled());
  useEffect(() => {
    const onHash = () => setViewState(settled());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const setView = (v: View) => {
    window.location.hash = toHash(v);
    setViewState(canonical(v));
  };
  return [view, setView];
}

/** The view the address names. A fragment that moved (Waiting to go out, Connections, Add-ons) is rewritten to the one that
 * took its place, so a bookmark opens it and the address then says where the person is. */
function settled(): View {
  const moved = movedTo(window.location.hash);
  if (moved) {
    try {
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#${moved}`);
    } catch {
      // The address can't be rewritten; the view still opens.
    }
  }
  return fromHash(window.location.hash);
}

/** Puts focus on Today's first-go line once it is on the page, after the walkthrough closes onto Today. The line may take a
 * moment to appear; the wait is short and gives up quietly when there is no such line. */
function useFocusFirstGo(): () => void {
  const [asked, setAsked] = useState(0);
  useEffect(() => {
    if (!asked) return;
    let tries = 0;
    const timer = window.setInterval(() => {
      const row = document.querySelector<HTMLElement>('[data-queue-line="first_go"]');
      tries += 1;
      if (row) {
        window.clearInterval(timer);
        row.scrollIntoView?.({ block: "center" });
        row.focus();
        // A row taller than the pane that holds it can't be centered whole; its button must still be on the screen.
        row.querySelector("button")?.scrollIntoView?.({ block: "nearest" });
      } else if (tries >= 25) {
        window.clearInterval(timer);
      }
    }, 200);
    return () => window.clearInterval(timer);
  }, [asked]);
  return () => setAsked(Date.now());
}
