// Handing something in (design 7.6): one box, and right under it whose words are in it. It starts on theirs, for pasted words too, and
// moves to someone else's by itself when a paste is plainly a message somebody sent (`sentBySomebody`), until the person says which. Their
// own words are their note (trusted; pasted ones are marked so, and a far-reaching step asks first); someone else's are material, never
// instructions, with an optional line of their own saying what to do with it. In a box that holds both, the lines they typed are their note
// and the rest is material, which the box says beside itself. One press sends the words, the paste and every file in one call: one piece of work, or none of it. It opens as a drawer from the right (a full-screen sheet on a phone), so the screen
// it was opened from stays in view. The X, Esc, a click outside and Back close it at once: what was in it is kept (`lib/kept-sheet.ts`)
// and is there when it is opened again. Cancel lets it go.
import { useQuery } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { api, ApiError, type HandInSheet, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { placeOptions } from "./PlaceOptions";
import { useSideFilter, useSides } from "../lib/sides";
import { SubmitDisclosure, useDisclosureGate } from "../ui/SubmitDisclosure";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Drawer } from "../ui/Drawer";
import { SegmentedControl } from "../ui/SegmentedControl";
import { Select } from "../ui/Select";
import { FormField } from "../ui/FormField";
import { FormBlock } from "../ui/FormBlock";
import { followHanded, handedKey } from "../lib/handed-news";
import { useHandedToast, useWaitsForStart, type Waits } from "../lib/handed-toast";
import type { HandInAbout } from "../lib/open-hand-in";
import type { PasteIt } from "../lib/paste-it";
import { dropSheet, keepSheet, newestSheet, newKey, sentOf, sheetHanded, sheetNotSent, sheetOpened, sheetSent, type KeptSheet, type Left, type OpenSheet } from "../lib/kept-sheet";
import { apart, authorOf, broughtText, holdsPasted, typedText, useOwnWords } from "../lib/own-words";
import { sentBySomebody, type PastedThing } from "../lib/paste";
import { useStagedFiles } from "../lib/staged-files";
import { useToasts } from "../lib/toasts";
import { StagedFileList } from "../ui/StagedFileList";
import { PointedParts } from "./PointedParts";
import { RememberPasswordButton } from "./RememberPassword";
import styles from "./HandIn.module.css";

const OwnContext = createContext<{ ids: Set<string>; add: (id: string) => void }>({
  ids: new Set(),
  add: () => undefined,
});

/** Requests the PM handed in from this screen: they show at once instead of waiting behind "N new". */
export function OwnRequestsProvider(props: { children: ReactNode }) {
  const [ids, setIds] = useState<Set<string>>(new Set());
  const add = useCallback((id: string) => setIds((prev) => new Set([...prev, id])), []);
  return <OwnContext.Provider value={{ ids, add }}>{props.children}</OwnContext.Provider>;
}

export function useOwnRequests(): Set<string> {
  return useContext(OwnContext).ids;
}

/** Mark a request the PM just handed in from anywhere on the screen, so it shows at once. */
export function useAddOwnRequest(): (id: string) => void {
  return useContext(OwnContext).add;
}

/** The key of the message about a sheet that was kept. */
const KEPT_TOAST = "handin-kept";

type Whose = "others" | "mine";
/** How sensitive the person says it is: the usual sends nothing, so the workspace's own rules decide. */
type Sensitivity = "" | "internal" | "restricted";
/** What became of a file that was handed in. */
type HandedStatus = "read" | "kept" | "voice" | "picture";

/** What the server did with a file, in the row's words: it was read, it waits to be turned into text, or it is kept unread. */
const statusOf = (file: S["HandedPart"]): HandedStatus => (file.state === "unread" ? "kept" : file.state === "read" ? "read" : file.kind === "voice" ? "voice" : "picture");

export function HandIn(props: { onClose: () => void; preset?: PasteIt | null; paste?: PastedThing | null; about?: HandInAbout | null }) {
  const { t } = useWords();
  const act = useAct();
  const own = useContext(OwnContext);
  // A paste taken from the page arrives as a source: shown as it is, never editable here, apart from the person's own line.
  // Opened on nothing of its own, it goes on with what was in it when it was last closed.
  const [kept] = useState(() => (props.paste || props.preset || props.about ? null : newestSheet()));
  const about = kept ? kept.about : props.about ?? null;
  const { push, withdraw } = useToasts();
  const pastedWords = props.paste?.text ?? (kept?.fixed ? kept.box.text : "");
  // Those words are shown as they came until they are handed in.
  const [fixed, setFixed] = useState(!!pastedWords);
  const { box, change, put } = useOwnWords(kept ? kept.box : broughtText(pastedWords));
  const text = box.text;
  // Whose words the box holds: what the person said, else what the box can tell from how they got there.
  const [picked, setPicked] = useState<Whose | null>(kept?.picked ?? null);
  const author = authorOf(box);
  const mixed = author === "mixed" && !fixed;
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });
  // Until the person's own name is here, or when it can't be read, a greeting to anybody by name counts as one to them.
  const myName = me.data ? me.data.full_name : null;
  const sent = author === "others" ? sentBySomebody(text, myName) : null;
  const whose: Whose = picked ?? (mixed || sent ? "others" : "mine");
  // A box that holds both, with nothing said about it: the lines they typed are theirs, the rest is what they brought in.
  const split = mixed && picked === null ? apart(box) : null;
  const brought = split ? split.brought : text;
  // Their own line, with what of it was pasted: pasted words there are asked about like any others.
  const { box: line, change: changeLine, put: putLine } = useOwnWords(kept?.todo ?? typedText(""));
  const todo = line.text;
  const [sensitivity, setSensitivity] = useState<Sensitivity>(kept?.sensitivity ?? "");
  const [project, setProject] = useState(kept?.project ?? props.preset?.project ?? props.about?.project ?? "");
  // Parts the note pointed at that couldn't be read: told after the hand-in, each with Paste it. `explain` says which part the
  // paste is for, when the person came here from one.
  const [receipt, setReceipt] = useState<S["PointedView"] | null>(null);
  const [explain, setExplain] = useState<string | null>(kept ? kept.explain : props.preset ? props.preset.words : null);
  const { justMe } = useSides();
  // With several sides the place starts on the side the screen is narrowed to, once that is known, until the person picks one.
  const filter = useSideFilter();
  const placed = useRef(!!(kept ?? props.preset?.project ?? props.about?.project));
  const pickProject = (next: string) => {
    placed.current = true;
    setProject(next);
  };
  useEffect(() => {
    if (placed.current || !filter.offered || !filter.ready) return;
    placed.current = true;
    if (filter.choice !== "all") setProject(filter.choice);
  }, [filter.ready, filter.offered, filter.choice]);
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  // Who may read it only matters when there is more than one AI account to choose between.
  const accounts = useQuery({ queryKey: ["ai-accounts"], queryFn: api.aiAccounts, retry: false });
  const severalAccounts = (accounts.data?.length ?? 0) > 1;
  const { rows: fileRows, stage, setRow, remove: removeFile } = useStagedFiles<HandedStatus>();
  const [key, setKey] = useState(() => kept?.key ?? newKey());
  // Opened again while it is on its way, it waits for the same answer.
  const [busy, setBusy] = useState(() => sentOf(key) !== null);
  // What stayed here when the rest was handed in.
  const [left, setLeft] = useState<Left | null>(kept?.left ?? null);
  // What is said of a press that didn't go: why, in the server's words (it names the file), until the files change or it is pressed again.
  const [refused, setRefused] = useState<string | null>(null);
  const todoBox = useRef<HTMLInputElement>(null);
  const waitsForStart = useWaitsForStart();
  const toast = useHandedToast();
  const first = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  // The cursor goes to the first field the person can type in: their own line when the source is already filled.
  useEffect(() => (pastedWords ? todoBox.current : first.current)?.focus(), [pastedWords]);

  useEffect(() => {
    if (props.paste?.files.length) stage(props.paste.files);
    if (props.about?.files?.length) stage(props.about.files);
    if (kept?.files.length) stage(kept.files);
    withdraw(KEPT_TOAST);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const staged = fileRows.filter((row) => row.status === "staged");
  const gate = useDisclosureGate();
  /** What the sheet says of the words in it: only what the person typed, or said is theirs, is ever the note. */
  const words = (): Pick<HandInSheet, "note" | "pasted"> => {
    const both = (...parts: string[]) => parts.filter((part) => part.trim() !== "").join("\n\n");
    if (split) return { note: both(split.typed, todo), pasted: split.brought };
    if (whose === "others") return { note: todo, pasted: text };
    return { note: picked === null || fixed ? both(text, todo) : text, pasted: "" };
  };
  const contents = (): KeptSheet => ({ key, box, fixed, todo: line, picked, sensitivity, project, about: about && { project: about.project, name: about.name }, explain, files: staged.map((row) => row.file), left });
  /** What becomes of the sheet once it was handed in: what went leaves it, and what the person added since stays, with nothing moved under
   * their hands. With nothing left it closes, or shows what became of each file. */
  const handed: OpenSheet["handed"] = (made, sent, rest) => {
    setBusy(false);
    setKey(newKey());
    made.files.forEach((file, n) => {
      const row = fileRows.find((one) => one.file === sent.files[n] && !one.sent);
      if (row) setRow(row.id, { name: file.name, status: statusOf(file), reason: file.reason ?? undefined, sent: true });
    });
    const unread = !!made.pointed?.unread.length;
    if (!rest && !unread && !sent.files.length) {
      props.onClose();
      return;
    }
    // What became of each file, and any part the note points at that couldn't be read (with Paste it), stays until the person chooses Done.
    if (made.pointed && unread) setReceipt({ ...made.pointed, project: made.pointed.project ?? (sent.project || null) });
    put(rest?.box ?? { text: "", marks: "" });
    setFixed(rest?.fixed ?? false);
    putLine(rest?.todo ?? typedText(""));
    setPicked(rest?.picked ?? null);
    setExplain(rest?.explain ?? null);
    setLeft(rest?.left ?? null);
    // The button pressed is off now, so the cursor goes back to the box: Escape and Tab keep working in the sheet.
    if (!rest) (first.current ?? todoBox.current)?.focus();
  };
  const open = useRef<OpenSheet>({ now: contents, handed, notSent: () => undefined });
  useLayoutEffect(() => {
    open.current = {
      now: contents,
      handed,
      notSent: (why) => {
        setBusy(false);
        setRefused(why);
      },
    };
  });
  useLayoutEffect(() => sheetOpened(key, { now: () => open.current.now(), handed: (...how) => open.current.handed(...how), notSent: (why) => open.current.notSent(why) }), [key]);
  /** The X, Esc, a click outside and Back: what is in the sheet is kept, and the message says so. */
  const keepAndClose = () => {
    if (dirty) {
      keepSheet(contents());
      push({ message: t("handin.kept"), key: KEPT_TOAST, action: { label: t("drawer.discard"), run: () => dropSheet(key) } });
    } else dropSheet(key);
    props.onClose();
  };
  const letGo = () => {
    dropSheet(key);
    props.onClose();
  };
  const submit = async () => {
    if (gate.blocked || busy) return;
    // The button pressed goes off while it is sent, so the cursor goes to the box: Escape still closes the sheet.
    if (document.activeElement instanceof HTMLButtonElement) (first.current ?? todoBox.current)?.focus();
    setBusy(true);
    setRefused(null);
    setLeft(null);
    const now = contents();
    sheetSent(now);
    const sheet: HandInSheet = { ...words(), key };
    if (picked === "mine") sheet.mine = true;
    // Any pasted words sent as theirs say so, however few, so that what reaches further than the work asks first.
    if ((split ? split.mixed : whose === "mine" && holdsPasted(box)) || (lineShown && holdsPasted(line))) sheet.brought = true;
    if (sensitivity) sheet.data_level = sensitivity;
    if (project) sheet.project = project;
    let waits: Waits = false;
    const done = await act(
      async () => {
        const made = await api.handInSheet(sheet, now.files);
        if (made.request) waits = await waitsForStart();
        return made;
      },
      (made) => {
        const stayed = sheetHanded(key, made);
        const said = made.request ? { ...toast(waits, t("toast.handed_in"), t("toast.handed_in_waiting")), key: handedKey(made.request) } : { message: t("toast.files_kept") };
        return stayed ? { ...said, message: `${said.message} ${t(`handin.left_kept.${stayed}`)}` } : said;
      },
      // Nothing of it was saved: the words and the files stay as they are, to change and send again.
      (error) => {
        const reason = error instanceof ApiError && error.detail ? t("handin.not_sent", { reason: error.detail }) : null;
        const where = sheetNotSent(key, reason ?? t("handin.no_answer"));
        // Closed while it was on its way: the message says it, and what was in the sheet is kept.
        if (where === "kept") push({ message: reason ? `${reason} ${t("handin.kept")}` : t("handin.kept_no_answer"), tone: "warn" });
        else if (where === "gone" && reason) push({ message: reason, tone: "warn" });
      },
    );
    if (!done?.request) return;
    own.add(done.request);
    if (!waits) followHanded(done.request);
  };

  const pasteIt = (words: string) => {
    if (receipt?.project) pickProject(receipt.project);
    setExplain(words);
    setReceipt(null);
    first.current?.focus();
  };

  // A paste that carries words as well as a picture remains an ordinary paste of text.
  const onPaste = (event: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const data = event.clipboardData;
    const files = Array.from(data?.files ?? []);
    if (files.length === 0 || data.getData("text")) return;
    event.preventDefault();
    stage(files);
  };

  const onDrop = (event: React.DragEvent<HTMLTextAreaElement>) => {
    const files = Array.from(event.dataTransfer.files);
    if (!files.length) return;
    event.preventDefault();
    stage(files);
  };

  // A file handed in is done as it is: with nothing typed, the way out says Done, and the Hand in beside it says why it waits.
  const finished = staged.length === 0 && fileRows.some((row) => row.sent) && !text.trim();
  // Their own line: for someone else's words, for a file, and as long as it holds words they typed there before the box showed whose it is.
  const lineShown = whose === "others" || fixed || (picked === null && (staged.length > 0 || todo.trim() !== ""));
  const message = whose === "others" ? sentBySomebody(brought, myName) : null;
  const speaker = message?.speaker ?? null;
  // Nothing is said of who wrote a file until the person says it: a document's own author decides, or they are asked.
  const onlyFiles = picked === null && !text.trim() && staged.length > 0;
  const dirty = text.trim() !== "" || todo.trim() !== "" || staged.length > 0;
  const choice = (
    <>
      {split && <p className="hint" data-handin-split="">{t(split.typed ? "handin.split" : "handin.split.none")}</p>}
      <span aria-hidden="true">{t(mixed ? "handin.whose_mixed" : "handin.whose")}</span>
      <SegmentedControl
        label={t(mixed ? "handin.whose_mixed" : "handin.whose")}
        options={[
          { value: "others", label: t("handin.whose.others") },
          { value: "mine", label: t("handin.whose.mine") },
        ]}
        value={split || onlyFiles ? null : whose}
        onChange={setPicked}
      />
      {whose === "mine" && !onlyFiles && <p className="hint">{t("handin.whose_hint.mine")}</p>}
    </>
  );
  return (
    <Drawer
      open
      wide
      title={t("handin.title")}
      onClose={keepAndClose}
      footer={
        <>
          <Button variant="quiet" onClick={letGo}>
            {t(finished || receipt ? "handin.done" : "action.cancel")}
          </Button>
          <Button variant="primary" type="submit" form="handin-form" disabled={busy || gate.blocked || (!text.trim() && staged.length === 0)} reason={text.trim() || staged.length ? gate.reason : t(finished ? "handin.reason_files" : "handin.reason")}>
            {t("handin.go")}
          </Button>
        </>
      }
    >
      <form
        id="handin-form"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        {receipt && (
          <div role="status" data-handin-receipt="">
            <p>{t("pointed.handed")}</p>
            <PointedParts pointed={receipt} onPaste={pasteIt} />
          </div>
        )}
        {refused && (
          <p role="alert" className="problem-note" data-handin-refused="">
            {refused}
          </p>
        )}
        {left && (
          <p role="status" className="hint" data-handin-left="">
            {t(`handin.left.${left}`)}
          </p>
        )}
        {explain && <p className="hint" data-paste-explain="">{t("pointed.explain", { words: explain })}</p>}
        {about && project === about.project && <p className="hint" data-handin-about="">{t("handin.about", { project: about.name })}</p>}
        <FormField id="handin-box" label={t("handin.box")}>
          <textarea
            id="handin-box"
            className="drop big"
            ref={first}
            value={text}
            readOnly={fixed}
            onChange={(e) => change(e.target.value, (e.nativeEvent as InputEvent).inputType)}
            onPaste={onPaste}
            onDragOver={(e) => e.preventDefault()}
            onDrop={onDrop}
            placeholder={t("handin.box_placeholder")}
          />
          <span className="file-pick">
            <Button type="button" variant="quiet" icon="upload" onClick={() => fileInput.current?.click()}>
              {t("handin.file.choose")}
            </Button>
          </span>
        </FormField>
        <FormBlock className="choice">{choice}</FormBlock>
        {whose === "others" && (split ? speaker !== null : text.trim() !== "") && (
          <FormBlock>
            <p className="hint" data-handin-source="">
              {speaker ? `${t(speaker.from ? "handin.source.from" : "handin.source.speaker", { speaker: speaker.name })} ` : message ? `${t("handin.source.message")} ` : ""}
              {split ? "" : t("handin.source.line")}
            </p>
          </FormBlock>
        )}
        {lineShown && (
          <FormField id="handin-todo" label={t("handin.todo")}>
            <input
              id="handin-todo"
              ref={todoBox}
              type="text"
              value={todo}
              onChange={(e) => changeLine(e.target.value, (e.nativeEvent as InputEvent).inputType)}
              placeholder={t("handin.todo_placeholder")}
            />
          </FormField>
        )}
        <input
          ref={fileInput}
          hidden
          type="file"
          multiple
          aria-label={t("handin.file.choose")}
          onChange={(event) => {
            const files = Array.from(event.target.files ?? []);
            event.target.value = "";
            stage(files);
          }}
        />
        <StagedFileList
          rows={fileRows}
          label={t("handin.file.list")}
          waits={t("handin.file.staged")}
          going={(row) => busy && !!sentOf(key)?.files.includes(row.file)}
          onRemove={(id) => {
            setRefused(null);
            removeFile(id);
          }}
          result={(row) =>
            row.status === "read"
              ? t("handin.file.read")
              : row.status === "kept"
                ? t("handin.file.kept")
                : row.status === "voice"
                  ? t("handin.file.voice")
                  : t("handin.picture.queued")
          }
        />
        <details className="more-options" data-handin-options="">
          <summary>{t("handin.options")}</summary>
          <div className={styles.options}>
          {severalAccounts && (
          <FormField id="handin-sensitivity" label={t("handin.sensitivity")}>
            <Select
              id="handin-sensitivity"
              value={sensitivity}
              aria-describedby="handin-sensitivity-hint"
              onChange={(e) => setSensitivity(e.target.value as Sensitivity)}
            >
              <option value="">{t("handin.sensitivity.usual")}</option>
              <option value="internal">{t("handin.sensitivity.internal")}</option>
              <option value="restricted">{t("handin.sensitivity.restricted")}</option>
            </Select>
            <span id="handin-sensitivity-hint" className="hint">
              {t("handin.sensitivity_hint")}
            </span>
          </FormField>
          )}
          {!justMe && (
          <FormField id="handin-project" label={t("handin.project")}>
            <Select
              id="handin-project"
              value={project}
              aria-describedby="handin-project-hint"
              onChange={(e) => pickProject(e.target.value)}
            >
              <option value="">{t("handin.project.none")}</option>
              {placeOptions(projects.data ?? [], t)}
            </Select>
            <span id="handin-project-hint" className="hint">
              {t("handin.project_hint")}
            </span>
          </FormField>
          )}
          <RememberPasswordButton />
          </div>
        </details>
        <SubmitDisclosure kind="hand_in" project={project || null} level={sensitivity || null} named={staged.length} {...gate.bind} />
      </form>
    </Drawer>
  );
}
