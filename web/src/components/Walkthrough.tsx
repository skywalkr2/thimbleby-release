// The new-start walkthrough (design 7.8): the setup as one guided path, full window, one screen at a time in the order a
// person needs them: Welcome (which is no step), then six counted steps, You, Work, Your AI account, Mail and calendar,
// People, Backups, and Done, with a wait for Reginald's first reading between Mail and People. The server decides each
// step's standing and its place ("You · 1 of 8", counting every row of the rail); this only draws them. Every screen says why it matters and
// can be skipped now and done later. The server keeps the screen the person is on, so it resumes where they left it,
// also after a restart. There is no way out of it as a whole: the AI, Mail and People steps (and the others) are left out one
// at a time, each after a confirmation that says what that gives up, and the screens after it follow what was left out.
// The core's own step forms are the ones the setup list uses.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { api, type S } from "../lib/api";
import { problemText } from "../lib/problem";
import { useIsNarrow } from "../lib/media";
import { useToastCount, useToasts } from "../lib/toasts";
import { after, before, counted, opening, SCREENS, standing, STEP_OF, stepOf, type Screen } from "../lib/walkthrough";
import { ContinueSlotProvider, useContinue, type ContinueSlot, type ContinueSpec } from "../lib/walkthrough-continue";
import { useLoadFailure } from "../lib/load-failure";
import { useSetupRecap } from "../lib/setup-recap";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { OfflineBanner } from "../ui/OfflineBanner";
import { Skeleton } from "../ui/Skeleton";
import { StepList, WorkspaceStep } from "./Welcome";
import { WalkthroughWelcome } from "./WalkthroughWelcome";
import { WalkthroughPeople } from "./WalkthroughPeople";
import { WorkStep } from "./WalkthroughWork";
import { AddConnection } from "./Sources";
import { mailboxHolds, NO_MAILBOX_TYPED } from "./MailServiceConnect";
import { calendarHolds, WalkthroughMail, type CalendarOffered } from "./WalkthroughMail";
import { DiscardConfirm } from "./DiscardConfirm";
import { WalkthroughReading } from "./WalkthroughReading";
import { ReginaldOn } from "./ReginaldOn";
import { SkipConfirm } from "./SkipConfirm";
import { WelcomeAi } from "./WelcomeAi";
import { WelcomeBackup } from "./WelcomeBackup";
import { StepFooter, WizardRail, WizardShell, WizardStep, type RailStep } from "../ui/Wizard";
import styles from "./Walkthrough.module.css";
import { Icon } from "../ui/Icon";
import { StateMark } from "../ui/StateMark";
import { SetupBrand, SetupHeaderBrand } from "./SetupBrand";

import { LoadFailed } from "../ui/LoadFailed";
export interface Handlers {
  onOpenPeople: () => void;
  onOpenAddons: () => void;
  onHandIn: () => void;
  onChooseSource: (plugin: string | null, kind?: string) => void;
}

/** What the screen is given: adding a connection happens inside the step itself, so it asks for no way to leave. */
type Given = Omit<Handlers, "onChooseSource">;

/** The form that adds a connection, in the mail step's own place. While it is open what the step still asks is out of sight, so
 * Continue waits for the form to be finished or cancelled; a step left out before goes on past a form nothing was typed in. */
function AddHere(props: { plugin: string | null; kind?: string; first: boolean; dirty: boolean; onDirty: (dirty: boolean) => void; onClose: () => void }) {
  const { t } = useWords();
  useContinue(props.first ? null : { run: async () => false, disabled: true, why: t("walkthrough.mail.form_open"), untouched: !props.dirty });
  return <AddConnection plugin={props.plugin} kind={props.kind} onClose={props.onClose} onDirty={props.onDirty} />;
}

export function Walkthrough(
  props: Given & {
    /** Open at this screen, when a line elsewhere sent the person to a step; `n` tells one request from the next. */
    at?: { screen: Screen; n: number } | null;
    /** The last button was pressed, and kept. */
    onDone: () => void;
  },
) {
  const { t } = useWords();
  const client = useQueryClient();
  const { dismissAll } = useToasts();
  const shownToasts = useToastCount();
  const foot = useRef<HTMLDivElement>(null);
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  const failure = useLoadFailure(setup);
  const [chosen, setChosen] = useState<Screen | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const reopened = useRef(false);
  // Opened again: from Today or Settings after it was finished or closed, or by a line elsewhere. Every screen then has a way
  // back to Today in its footer.
  const again = useRef(false);
  const requested = useRef(0);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  // The confirmation of leaving the screen's step out, while it is open.
  const [confirming, setConfirming] = useState(false);
  // The screen's own question before Continue goes on (see `ContinueSpec.confirmFirst`): its key, and whether it was answered yes.
  const [asking, setAsking] = useState<string | null>(null);
  const asked = useRef(false);
  // Whether the person moved forward to the screen they are on (a finished reading then moves on by itself) or came to it by
  // going back or picking it in the list.
  const forward = useRef(false);
  // The form that adds a connection, shown in the mail step's own place while it is open, then back to the step; and whether
  // something was typed in it. It belongs to that step, and goes with it.
  const [adding, setAdding] = useState<{ plugin: string | null; kind?: string } | null>(null);
  const [formTyped, setFormTyped] = useState(false);
  const openForm = (form: { plugin: string | null; kind?: string } | null) => {
    setAdding(form);
    setFormTyped(false);
  };
  // The calendars the mail step offers for the mailboxes connected on this visit.
  const [calendars, setCalendars] = useState<CalendarOffered[]>([]);
  // What is typed there for a mailbox and not connected yet.
  const [mailbox, setMailbox] = useState(NO_MAILBOX_TYPED);
  const watched = useQuery({ queryKey: ["watch"], queryFn: api.watchSources, enabled: calendars.length > 0 });
  // A move the person asked for while something typed on the step would go with it: made once they say to discard it.
  const [leavingFor, setLeavingFor] = useState<{ move: () => void } | null>(null);
  const holdsTyped = (!!adding && formTyped) || mailboxHolds(mailbox) || calendarHolds(calendars, watched.data);
  const leave = (move: () => void) => (holdsTyped ? setLeavingFor({ move }) : move());
  /** What belongs to the screen being left goes with it: its form, its offers, its questions and what went wrong on it. */
  const clearScreen = () => {
    openForm(null);
    setCalendars([]);
    setMailbox(NO_MAILBOX_TYPED);
    setLeavingFor(null);
    setConfirming(false);
    setAsking(null);
    setProblem("");
  };
  // On a phone the list of steps is behind a Steps button; this is whether it is showing.
  const [listOpen, setListOpen] = useState(false);
  const narrow = useIsNarrow();
  // What Continue does on this screen, as the screen says (see `useContinue`): kept in a ref and only drawn again when what
  // shows of it changes.
  const slot = useRef<ContinueSpec | null>(null);
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  const register: ContinueSlot = useCallback((spec) => {
    const before = slot.current;
    slot.current = spec;
    if (!before !== !spec || before?.disabled !== spec?.disabled || before?.untouched !== spec?.untouched || before?.why !== spec?.why || before?.label !== spec?.label || before?.inline !== spec?.inline || before?.quiet !== spec?.quiet || before?.note !== spec?.note || before?.confirmFirst !== spec?.confirmFirst) redraw();
  }, []);
  const data = setup.data;
  // The screen the server named when this opened stays until the person moves: finishing a step must not move them on.
  const first = useRef<Screen | null>(null);
  if (data && first.current === null) first.current = data.walkthrough.step;
  // The welcome is part of the first screen (the server may still name it for a new start).
  const current: Screen | null = data ? opening(chosen ?? props.at?.screen ?? first.current) : null;

  // How often the person has moved to a screen: a Continue that is still being answered when they pick another step stays out of their way.
  const moves = useRef(0);

  // The request being sent, so the next waits for it: requests sent together can be handled in either order, and an
  // earlier screen arriving after a later one would be the one remembered.
  const sending = useRef<Promise<void>>(Promise.resolve());

  /** Keep where the walkthrough stands on the server, and in the list the other screens read. One request at a time,
   * in the order they were made. */
  const keep = (body: S["WalkthroughIn"]): Promise<void> => {
    const send = async () => {
      try {
        const view = await api.keepWalkthrough(body);
        client.setQueryData<S["SetupView"]>(["setup"], (old) => (old ? { ...old, walkthrough: view } : old));
      } catch {
        // The screen still works; it just won't be remembered.
      }
    };
    sending.current = sending.current.then(send);
    return sending.current;
  };

  // Keeping its screen records that it was shown, so it opens by itself again only while something it needs is missing. Opening
  // it is the person's choice, so one closed before is open again from here; one finished before stays finished, so what Today
  // shows of setup is unchanged by looking at a step, and the screen it shows offers the way back to Today (`again`).
  useEffect(() => {
    if (!data || !current || reopened.current) return;
    reopened.current = true;
    again.current = data.walkthrough.closed || data.walkthrough.finished || !!props.at;
    void keep({ step: current, ...(data.walkthrough.closed ? { closed: false } : {}) });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  // Setup finished in another tab or window on this workspace (the server says so; the app hears every change): this window
  // leaves the walkthrough too, with no reload. Only a finish that came after this window saw it open counts.
  const sawOpen = useRef(false);
  const leaving = useRef(false);
  const ended = !!data?.walkthrough.finished;
  useEffect(() => {
    if (!data) return;
    if (!ended) sawOpen.current = true;
    else if (sawOpen.current && !leaving.current) {
      leaving.current = true;
      props.onDone();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, ended]);

  // A later request to open at a screen (the setup line, a status line) moves to it.
  useEffect(() => {
    if (!props.at || props.at.n === requested.current) return;
    requested.current = props.at.n;
    const { screen } = props.at;
    leave(() => {
      moves.current += 1;
      clearScreen();
      setChosen(screen);
      again.current = true;
      void keep({ step: screen, closed: false });
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.at?.n]);

  // On opening and on every move, the cursor goes to the screen's heading, never into a field or onto a button (design 7.0:
  // a person who opens a form puts the cursor in its first field; a step that opens by itself starts at its heading).
  useEffect(() => {
    if (current) heading.current?.focus();
  }, [current]);

  // What a screen said in a toast is about that screen: moving to another one clears it.
  const shownScreen = useRef<Screen | null>(null);
  useEffect(() => {
    if (current && shownScreen.current && shownScreen.current !== current) dismissAll();
    if (current) shownScreen.current = current;
  }, [current, dismissAll]);

  // A toast that appears over the screen's own buttons, or over the group of controls the person is working in, moves them
  // clear of it: the page has made room under its last row (the stack's height), and it scrolls by what is covered. Controls
  // that are off the screen stay put.
  useEffect(() => {
    if (!shownToasts) return;
    // After the page has made room for them.
    const frame = window.requestAnimationFrame(() => {
      const toasts = document.querySelector("[data-toast-region]")?.getBoundingClientRect();
      if (!toasts) return;
      const active = document.activeElement instanceof HTMLElement ? document.activeElement.closest("fieldset, .field, form") : null;
      const covered = [foot.current, active]
        .map((el) => el?.getBoundingClientRect())
        .filter((box): box is DOMRect => !!box && box.top < window.innerHeight && box.bottom > toasts.top);
      if (covered.length === 0) return;
      window.scrollBy?.({ top: Math.max(...covered.map((box) => box.bottom - toasts.top + 8)) });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [shownToasts]);

  if (!data || !current) {
    return (
      <div className={styles.root}>
        <div className={styles.layout}>{failure.failed ? <LoadFailed message={t("welcome.failed")} onRetry={() => void setup.refetch()} /> : <Skeleton />}</div>
      </div>
    );
  }

  const steps = data.steps;
  const go = (screen: Screen, how: "forward" | "free" = "free") => {
    moves.current += 1;
    forward.current = how === "forward";
    clearScreen();
    setChosen(screen);
    setListOpen(false);
    void keep({ step: screen });
  };
  const here = standing(steps, current);
  // With nothing connected the mail step has one way on, "I'll do this later"; a Continue beside it would do the same thing.
  // Continue comes once something is connected (the step is done), or once the step was left for later.
  // The wait for the first reading is passed by when there is nothing to wait for (mail left out, no AI account, or the reading is
  // already done: Back never lands on a finished wait with no counts, design 7.8); read from
  // the answer as it stands after what the screen saved, never from the one this screen was drawn with.
  const noWait = (view?: S["SetupView"]) => (view ?? client.getQueryData<S["SetupView"]>(["setup"]) ?? data).reading.state !== "working";
  const next = after(current, noWait(data));
  const previous = before(current, noWait(data));

  /** Leaves the screen's step out, once confirmed, and goes on. */
  const skip = async () => {
    const id = STEP_OF[current];
    if (!id) return;
    const from = moves.current;
    setBusy(true);
    setProblem("");
    try {
      await api.skipStep(id);
      await client.invalidateQueries({ queryKey: ["setup"] });
      setConfirming(false);
      const onward = after(current, noWait());
      if (onward && moves.current === from) go(onward, "forward");
    } catch (err) {
      setProblem(problemText(err, t));
    } finally {
      setBusy(false);
    }
  };

  /** Leaving the step out was confirmed; something typed on it is asked about once more, in place of that question. */
  const leaveOut = () => {
    if (holdsTyped) setConfirming(false);
    leave(() => void skip());
  };

  /** Continue: what the screen saves (when it has something), then the next screen. A screen that says it couldn't save
   * keeps the person where they are. */
  const carryOn = async () => {
    // Going on from People with nobody added or ticked leaves the step out in the one press: nothing is lost by it (people are added
    // any time, and the assistant asks about names it doesn't know), and the last screen offers the way back.
    if (current === "people" && here === "todo" && !slot.current?.saves) {
      await skip();
      return;
    }
    const spec = slot.current;
    if (spec?.confirmFirst && !asked.current) {
      setAsking(spec.confirmFirst);
      return;
    }
    asked.current = false;
    const from = moves.current;
    // This press is the one that saves the account when the AI step was not yet done and the assistant not yet on: the person stays
    // on the step to turn it on, even if the go is given while the press is still waiting for the screen to be read again.
    const savesAccount = current === "ai" && !aiDone && !data.first_go_given;
    if (spec) {
      setBusy(true);
      setProblem("");
      try {
        if ((await spec.run()) === false) return;
      } catch (err) {
        setProblem(problemText(err, t));
        return;
      } finally {
        setBusy(false);
      }
    }
    // What the screen saved is what the list of steps and Today's line read, so they are read again now.
    await client.invalidateQueries({ queryKey: ["setup"] });
    // An account just added and checked leaves the person on the AI step, where turning the assistant on is offered next.
    if (current === "ai") {
      const view = client.getQueryData<S["SetupView"]>(["setup"]);
      if (view && view.steps.some((s) => s.id === "ai" && s.done) && (savesAccount || !view.first_go_given)) return;
    }
    const onward = after(current, noWait());
    if (onward && moves.current === from) go(onward, "forward");
  };

  const finish = async () => {
    leaving.current = true;
    await keep({ finished: true });
    props.onDone();
  };
  // The way back to Today from a step opened again: it leaves where setup stands as it was (finished or not).
  const toToday = () => {
    leaving.current = true;
    props.onDone();
  };

  // The last screen says what is so from the records: its heading and what it promises of Today follow what is set up and
  // what waits for the person's first go, never a fixed sentence.
  const left = steps.some((s) => s.counted && !s.done);
  const waitingGo = data.first_go_waiting > 0;
  const screenName = (screen: Screen) => t(screen === "done" && left ? "walkthrough.screen.done_left" : `walkthrough.screen.${screen}`);
  // The last screen's own heading says how it ended: "You're set." when nothing is left (the rail keeps the step's own name).
  const stepTitle = current === "done" && !left ? t("walkthrough.done.title_all") : screenName(current);
  const brand = current === "you" || current === "done";
  const why = current === "done" ? t(waitingGo ? "walkthrough.why.done" : left ? "walkthrough.why.done_left" : "walkthrough.why.done_all") : t(`walkthrough.why.${current}`);
  const stepData = (id: string) => steps.find((s) => s.id === id);
  const aiDone = !!stepData("ai")?.done;
  // The AI step goes on only once the assistant is turned on there: its first go is given in this step.
  const needsGo = current === "ai" && aiDone && !data.first_go_given;
  // A step left out before goes on as it is while its form is untouched. Once something is chosen or typed there, what the form
  // still needs holds Continue back with its reason, so nothing filled in is ever left behind without a word.
  const passOn = here === "skipped" && !!slot.current?.disabled && !!slot.current.untouched;
  const heldBack = here === "skipped" && !!slot.current?.disabled && !passOn;
  const hasMailSteps = steps.some((s) => s.group === "mail" && !!s.plugin && !s.sign_in);
  const handlers = {
    onOpenPeople: props.onOpenPeople,
    onOpenAddons: props.onOpenAddons,
    onHandIn: props.onHandIn,
    onChooseSource: (plugin: string | null, kind?: string) => openForm({ plugin, kind }),
  };

  const railSteps: RailStep[] = SCREENS.filter((screen) => !(screen === "reading" && noWait(data) && current !== "reading")).map((screen) => {
    const state = standing(steps, screen);
    const reason = stepOf(steps, screen)?.reason;
    return {
      id: screen,
      label: screenName(screen),
      state,
      stateWords: state === "skipped" ? t(reason ? `walkthrough.state.skipped_${reason}` : "walkthrough.state.skipped") : undefined,
      doneWords: t("walkthrough.state.done"),
      current: screen === current,
      hereWords: t("walkthrough.here"),
      numbered: screen !== "done" && screen !== "reading",
    };
  });
  // The steps are numbered as Today's setup line counts them (the seven that count); the last row, where things stand, is
  // the summary of them and has no number, so "Step 7 of 7" and "6 of 7 done" are the same seven.
  const numbered = railSteps.filter((step) => step.id !== "done" && step.id !== "reading");
  const railAt = numbered.findIndex((step) => step.id === current);
  const position = railAt >= 0 ? { n: railAt + 1, total: numbered.length } : null;
  const stepsToggle = (
    <Button size="sm" aria-expanded={listOpen} aria-controls="walkthrough-steps" onClick={() => setListOpen((open) => !open)}>
      {t("walkthrough.steps")}
    </Button>
  );
  return (
    <ContinueSlotProvider value={register}>
      <WizardShell
        data-walkthrough=""
        brand={<SetupHeaderBrand />}
        titleId="walkthrough-title"
        title={t("walkthrough.title")}
        intro={current === "you" ? t("walkthrough.intro") : undefined}
        banner={<OfflineBanner words={{ title: "walkthrough.offline.title", text: "walkthrough.offline.text" }} />}
        headAction={narrow ? stepsToggle : undefined}
        rail={
            <WizardRail
              label={t("walkthrough.screens")}
              place={position ? t("walkthrough.place", { label: screenName(current), ...position }) : screenName(current)}
              stepsLabel={t("walkthrough.steps")}
              open={listOpen}
              onToggle={() => setListOpen((open) => !open)}
              listId="walkthrough-steps"
              steps={railSteps}
              onGo={(id) => leave(() => go(id as Screen))}
              toggle={narrow ? null : stepsToggle}
            />
        }
      >
        <WizardStep
          brand={brand ? <SetupBrand /> : undefined}
          eyebrow={position ? t("walkthrough.step_of", position) : current === "done" && left ? t("walkthrough.done.eyebrow") : undefined}
          title={stepTitle}
          titleId="walkthrough-screen-title"
          titleRef={heading}
          explanation={why}
          screen={current}
          footer={
            <StepFooter
              footRef={foot}
              note={slot.current?.note}
              back={previous ? <Button onClick={() => leave(() => go(previous))}>{t("walkthrough.back")}</Button> : undefined}
              later={
                <>
                  {again.current && current !== "done" && (
                    <Button variant="quiet" disabled={busy} data-to-today="" onClick={() => leave(toToday)}>
                      {t("walkthrough.finish")}
                    </Button>
                  )}
                  {
                    // A step left out before whose form was begun can be left out again, where there is no Go to Today to leave by.
                    // People's own primary says "Skip for now" while nobody is added, so it has no second skip beside it.
                    current !== "done" && current !== "people" && (here === "todo" || (heldBack && !again.current)) && STEP_OF[current] ? (
                      <Button variant="quiet" disabled={busy} onClick={() => setConfirming(true)}>
                        {t("walkthrough.skip")}
                      </Button>
                    ) : undefined
                  }
                </>
              }
              primary={
                current === "done" ? (
                  <Button variant="primary" onClick={() => void finish()}>
                    {t("walkthrough.finish")}
                  </Button>
                ) : next && !(current === "mail" && here === "todo" && !slot.current) && !slot.current?.inline ? (
                  <Button
                    variant={slot.current?.quiet ? "secondary" : "primary"}
                    loading={busy}
                    disabled={(!!slot.current?.disabled && !passOn) || needsGo}
                    reason={slot.current?.disabled && !passOn ? slot.current.why : needsGo ? t("reginald_on.needed") : undefined}
                    onClick={() => leave(() => (passOn ? go(next, "forward") : void carryOn()))}
                  >
                    {slot.current?.label ?? t("walkthrough.next")}
                  </Button>
                ) : undefined
              }
            />
          }
        >
          {adding && current === "mail" && (
            <AddHere plugin={adding.plugin} kind={adding.kind} first={here === "todo"} dirty={formTyped} onDirty={setFormTyped} onClose={() => openForm(null)} />
          )}
          {!(adding && current === "mail") && (
          <>
          {current === "you" && <WalkthroughWelcome />}
          {current === "you" && <WorkspaceStep done={here !== "todo"} onContinue={next ? () => go(next, "forward") : undefined} />}
          {current === "work" && <WorkStep done={here !== "todo"} onContinue={next ? () => go(next, "forward") : undefined} />}
          {current === "ai" && (
            <>
              <WelcomeAi local={data.local} done={aiDone} />
              {aiDone && <ReginaldOn />}
            </>
          )}
          {current === "mail" && (
            <>
              <WalkthroughMail
                local={data.local}
                onChooseSource={handlers.onChooseSource}
                calendars={calendars}
                onCalendars={setCalendars}
                typed={mailbox}
                onTyped={setMailbox}
                onOpenAddons={() => leave(props.onOpenAddons)}
              />
              {hasMailSteps && <StepList include={(s) => s.group === "mail" && !!s.plugin && !s.sign_in} {...handlers} />}
            </>
          )}
          {current === "backup" && <WelcomeBackup local={data.local} />}
          {current === "reading" && <WalkthroughReading autoAdvance={forward.current} onDone={() => next && go(next, "forward")} />}
          {current === "people" && <WalkthroughPeople done={here !== "todo"} byHand={data.people_by_hand} companyWords={data.company_words} />}
          {current === "done" && <DoneScreen go={go} finished={!left} {...handlers} />}
          </>
          )}
          {problem && (
            <p className="problem-note" role="alert">
              {problem}
            </p>
          )}
          {asking && (
            <SkipConfirm
              step={asking}
              confirmLabel={t(`walkthrough.skip.${asking}.confirm`)}
              cancelLabel={t(`walkthrough.skip.${asking}.cancel`)}
              onCancel={() => setAsking(null)}
              onConfirm={() => {
                asked.current = true;
                setAsking(null);
                void carryOn();
              }}
            />
          )}
          {confirming && STEP_OF[current] && <SkipConfirm step={STEP_OF[current] as string} busy={busy} onCancel={() => setConfirming(false)} onConfirm={leaveOut} />}
          {leavingFor && (
            <DiscardConfirm
              onKeep={() => setLeavingFor(null)}
              onDiscard={() => {
                const { move } = leavingFor;
                clearScreen();
                move();
              }}
            />
          )}
        </WizardStep>
      </WizardShell>
    </ContinueSlotProvider>
  );
}

/** The last screen: what was set up, by name, and what was skipped (each with a way back to it), then where the optional extras are. */
function DoneScreen(props: Handlers & { go: (screen: Screen) => void; finished: boolean }) {
  const { t } = useWords();
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  const recap = useSetupRecap();
  if (!setup.data) return <Skeleton />;
  // The rows stand in the order of the steps the person walked through, never the order the server lists them.
  const place = (group: string) => {
    const at = SCREENS.indexOf(group as Screen);
    return at < 0 ? SCREENS.length : at;
  };
  const steps = [...counted(setup.data.steps)].sort((a, b) => place(a.group) - place(b.group));
  return (
    <>
      {props.finished && (
        <p className={styles.brandLine} data-brand-line="">
          {t("walkthrough.welcome.brand_line")}
        </p>
      )}
      <ul className={styles.recap} aria-label={t("walkthrough.done.recap")}>
        {steps.map((step) => {
          const screen = step.group;
          const state = step.done ? "done" : step.skipped ? "skipped" : "todo";
          const label = t(`walkthrough.screen.${screen}`);
          const said = state === "skipped" && step.reason ? `walkthrough.done.skipped_${step.reason}` : `walkthrough.done.${state}`;
          return (
            <li key={step.id} data-step={step.id} data-state={state}>
              <span className={styles.what}>
                <span className={`what ${styles.label}`}>{label}</span>
                {state === "done" &&
                  recap(screen as Screen).map((line) => (
                    <span key={line} className={styles.detail}>
                      {line}
                    </span>
                  ))}
              </span>
              {/* One status pattern: a check for a finished step (said to a screen reader as a word), a dot and the word for the rest. */}
              <span className={styles.state}>
                {state === "done" ? (
                  <>
                    <Icon name="check" size={16} />
                    <span className="sr">{t(said)}</span>
                  </>
                ) : (
                  <StateMark tone="neutral">{t(said)}</StateMark>
                )}
              </span>
              <span className={styles.act}>
                {state !== "done" && (
                  <Button
                    variant="quiet"
                    aria-label={t("walkthrough.done.set_up_named", { label })}
                    onClick={() => props.go(screen)}
                  >
                    {t("walkthrough.done.set_up")}
                  </Button>
                )}
              </span>
            </li>
          );
        })}
      </ul>
      <p className={styles.aside} data-extras-pointer="">{t("walkthrough.extras.in_settings")}</p>
      <p className={styles.aside}>{t(setup.data.first_go_waiting > 0 ? "walkthrough.done.next" : steps.some((s) => s.id === "ai" && s.done) ? "walkthrough.done.next_hand_in" : "walkthrough.done.next_no_ai")}</p>
      <p className={styles.aside} data-window-only="">
        {t("walkthrough.done.window_only")}
      </p>
    </>
  );
}
