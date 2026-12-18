// Handing something in (design 7.6): one box, and a required choice of whose words are in it. "Someone else's" (the
// default) sends the box as pasted content (untrusted: material, never instructions) with an optional line saying what
// to do with it, which is the PM's own note (trusted). "Mine" sends the box as the PM's note. Either way the assistant
// always knows which words are the PM's. It opens as a drawer from the right (a full-screen sheet on a phone), so the screen
// it was opened from stays in view; closing it with words in the box asks first.
import { useQuery } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { api, ApiError, type S } from "../lib/api";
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
import { useHandedToast, useWaitsForStart, type Waits } from "../lib/handed-toast";
import type { PasteIt } from "../lib/paste-it";
import { speakerOf, type PastedThing } from "../lib/paste";
import { useStagedFiles, type StagedRow } from "../lib/staged-files";
import { StagedFileList } from "../ui/StagedFileList";
import { PointedParts } from "./PointedParts";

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

type Whose = "others" | "mine";
/** How sensitive the person says it is: the usual sends nothing, so the workspace's own rules decide. */
type Sensitivity = "" | "internal" | "restricted";
/** What became of a file that was handed in. */
type HandedStatus = "read" | "kept" | "voice" | "picture";
type FileRow = StagedRow<HandedStatus>;

export function HandIn(props: { onClose: () => void; preset?: PasteIt | null; paste?: PastedThing | null }) {
  const { t } = useWords();
  const act = useAct();
  const own = useContext(OwnContext);
  // A paste taken from the page arrives as a source: shown as it is, never editable here, apart from the person's own line.
  const pastedWords = props.paste?.text ?? "";
  const [text, setText] = useState(pastedWords);
  const [whose, setWhose] = useState<Whose>("others");
  const [todo, setTodo] = useState("");
  const [sensitivity, setSensitivity] = useState<Sensitivity>("");
  const [project, setProject] = useState(props.preset?.project ?? "");
  // Parts the note pointed at that couldn't be read: told after the hand-in, each with Paste it. `explain` says which part the
  // paste is for, when the person came here from one.
  const [receipt, setReceipt] = useState<S["PointedView"] | null>(null);
  const [explain, setExplain] = useState<string | null>(props.preset ? props.preset.words : null);
  const { justMe } = useSides();
  // With several sides the place starts on the side the screen is narrowed to, once that is known, until the person picks one.
  const filter = useSideFilter();
  const placed = useRef(!!props.preset?.project);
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
  const [busy, setBusy] = useState(false);
  const { rows: fileRows, stage, setRow, remove: removeFile } = useStagedFiles<HandedStatus>();
  const todoBox = useRef<HTMLInputElement>(null);
  const waitsForStart = useWaitsForStart();
  const toast = useHandedToast();
  const first = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  // The cursor goes to the first field the person can type in: their own line when the source is already filled.
  useEffect(() => (pastedWords ? todoBox.current : first.current)?.focus(), [pastedWords]);

  useEffect(() => {
    if (props.paste?.files.length) stage(props.paste.files);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Posts one staged file with the call for its kind, and returns the row's outcome. A refusal names the file; the others still go.
  const postFile = async (row: FileRow): Promise<Partial<FileRow>> => {
    let refusal: ApiError | undefined;
    const keep = async <T,>(call: () => Promise<T>, toast?: () => { message: string }) =>
      act(async () => {
        try {
          return await call();
        } catch (error) {
          if (error instanceof ApiError) refusal = error;
          throw error;
        }
      }, toast);
    const options = { note: whose === "others" ? todo : undefined, project: project || undefined, data_level: sensitivity || undefined };
    if (row.kind === "picture") {
      const handed = await keep(() => api.handInImage(row.file, options));
      if (handed) {
        if (handed.request) own.add(handed.request);
        return { status: handed.status === "queued" ? "picture" : "kept", reason: handed.reason ?? undefined };
      }
    } else if (row.kind === "document") {
      const result = await keep(() => api.handInFile(row.file, options));
      if (result) {
        if (result.request) own.add(result.request);
        if (result.pointed?.unread.length) setReceipt(result.pointed);
        return { name: result.name, status: result.status, reason: result.reason ?? undefined };
      }
    } else {
      const handed = await keep(
        () => api.handInAudio(row.file, project || undefined),
        () => ({ message: t("toast.voice_handed_in", { name: row.name }) }),
      );
      if (handed) {
        own.add(handed.request);
        return { status: "voice" };
      }
    }
    return { status: "refused", reason: refusal?.detail };
  };

  const staged = fileRows.filter((row) => row.status === "staged");
  const gate = useDisclosureGate();
  const submit = async () => {
    if (gate.blocked) return;
    setBusy(true);
    // Staged files go first, each with its own call; a refused one is named and the others still go.
    for (const row of staged) setRow(row.id, { ...(await postFile(row)), sent: true });
    if (!text.trim()) {
      setBusy(false);
      return;
    }
    // Someone else's words are always material (pasted); only the PM's own words are ever sent as the note.
    const words = whose === "mine" ? { note: text, pasted: "" } : { note: todo, pasted: text };
    const body: S["HandIn"] = { ...words };
    if (sensitivity) body.data_level = sensitivity;
    if (project) body.project = project;
    let waits: Waits = false;
    const handed = await act(
      async () => {
        const made = await api.handIn(body);
        waits = await waitsForStart();
        return made;
      },
      (made) => toast(waits, t("toast.handed_in"), t("toast.handed_in_waiting"), t("toast.handed_in_see"), made.request),
    );
    setBusy(false);
    if (handed) {
      own.add(handed.request);
      if (handed.pointed?.unread.length) {
        // The hand-in went; the parts it couldn't read are named here, with Paste it, before the drawer closes.
        setReceipt({ ...handed.pointed, project: handed.pointed.project ?? (project || null) });
        setText("");
        setTodo("");
        setExplain(null);
      } else if (staged.length) {
        // Files were posted too: their outcomes stay on screen until the person chooses Done.
        setText("");
        setTodo("");
      } else props.onClose();
    }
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
  const speaker = whose === "others" ? speakerOf(text) : null;
  return (
    <Drawer
      open
      wide
      title={t("handin.title")}
      onClose={props.onClose}
      dirty={text.trim() !== "" || todo.trim() !== "" || staged.length > 0}
      footer={
        <>
          <Button variant="quiet" onClick={props.onClose}>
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
        {explain && <p className="hint" data-paste-explain="">{t("pointed.explain", { words: explain })}</p>}
        <FormField id="handin-box" label={t("handin.box")}>
          <textarea
            id="handin-box"
            className="drop big"
            ref={first}
            value={text}
            readOnly={!!pastedWords}
            onChange={(e) => {
              setText(e.target.value);
            }}
            onPaste={onPaste}
            onDragOver={(e) => e.preventDefault()}
            onDrop={onDrop}
            placeholder={t("handin.box_placeholder")}
          />
        </FormField>
        {whose === "others" && text.trim() !== "" && (
          <p className="hint" data-handin-source="">
            {speaker ? `${t("handin.source.speaker", { speaker })} ` : ""}
            {t("handin.source.line")}
          </p>
        )}
        {whose === "others" && (
          <FormField id="handin-todo" label={t("handin.todo")}>
            <input
              id="handin-todo"
              ref={todoBox}
              type="text"
              value={todo}
              onChange={(e) => setTodo(e.target.value)}
              placeholder={t("handin.todo_placeholder")}
            />
          </FormField>
        )}
        <div className="file-pick">
          <Button type="button" icon="upload" disabled={busy} onClick={() => fileInput.current?.click()}>
            {t("handin.file.choose")}
          </Button>
        </div>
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
          onRemove={removeFile}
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
        {!pastedWords && (
        <FormBlock className="choice">
            <span aria-hidden="true">{t("handin.whose")}</span>
            <SegmentedControl
              label={t("handin.whose")}
              options={[
                { value: "others", label: t("handin.whose.others") },
                { value: "mine", label: t("handin.whose.mine") },
              ]}
              value={whose}
              onChange={setWhose}
            />
            <p className="hint">{t(whose === "mine" ? "handin.whose_hint.mine" : "handin.whose_hint.others")}</p>
          </FormBlock>
        )}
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
        </details>
        <SubmitDisclosure kind="hand_in" project={project || null} level={sensitivity || null} named={staged.length} {...gate.bind} />
      </form>
    </Drawer>
  );
}
