// Files (design 5.3, 7.15): what has been added, one row each, with Open as the row's one primary action, and a details pane
// beside the list for the file chosen: a preview, where it came from and what refers to it. Plugins' actions for a file are
// in its menu (a file that can become something says so there, by the action's own label); the actions of an add-on that work on
// the whole workspace are the add-on's own screen's, never buttons here. With a side beside Personal the list can be
// narrowed to one side; a file in no project, or in one on no side, shows under every choice.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, type S } from "../lib/api";
import { fetchText, openFile } from "../lib/authed-file";
import { AuthImage } from "../ui/AuthImage";
import { day } from "../lib/dates";
import { useSize } from "../lib/files";
import { useListChoice, type ListChoice } from "../lib/list-choice";
import { useMediaQuery } from "../lib/media";
import { PANE_QUERY } from "../lib/widths";
import { usePluginActions } from "../lib/plugin-actions";
import { onSide, useSideFilter, useSideOf, useSides } from "../lib/sides";
import { recordView, viewHref } from "../lib/views";
import { cut, usePages } from "../lib/pages";
import { useWords } from "../lib/wording";
import { ListDetail } from "../ui/ListDetail";
import { FilteredEmpty } from "../ui/FilteredEmpty";
import { ListState } from "../ui/ListState";
import { Skeleton } from "../ui/Skeleton";
import { useActionReview } from "./ActionReview";
import { AddFile } from "./AddFile";
import { useFileEdits } from "./FileEdit";
import { restoreFocus } from "./ModalPanel";
import { RowMenu, type MenuAction } from "./RowMenu";
import { EmptyState } from "../ui/EmptyState";
import { PageHeader } from "../ui/PageHeader";
import { Pill } from "../ui/Pill";
import { Button, ButtonLink } from "../ui/Button";
import { Actions } from "../ui/Actions";
import { Paged } from "../ui/Pager";
import { RowList } from "../ui/RowList";
import { Row, ExpandableRow } from "../ui/Row";
import { DefinitionList, Definition } from "../ui/DefinitionList";
/** The media types shown as text in the preview, and how much of the start of one is shown. */
const TEXT_TYPES = ["text/plain", "text/markdown", "text/csv"];
const PREVIEW_CHARS = 2000;
/** The media types the app shows as pictures (the same ones the server serves inline). */
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];

export function Files() {
  const { t } = useWords();
  const files = useQuery({ queryKey: ["files"], queryFn: api.files });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [adding, setAdding] = useState(false);
  // A file dropped on, or chosen in, the empty page is the one the Add form opens with.
  const [dropped, setDropped] = useState<File | null>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const names = new Map((projects.data ?? []).map((p) => [p.id, p.name]));
  // A file filed on a side and in none of its projects is "in <side>, not in a project", never in a project.
  const sides = new Set((projects.data ?? []).filter((p) => p.side).map((p) => p.id));
  const side = useSideFilter();
  const sideOf = useSideOf();
  // With nothing beside Personal, a file filed on Personal itself has no place to say: it is simply the person's.
  const { justMe } = useSides();
  const placeOf = (project: string | null | undefined) => (project && !(justMe && sides.has(project)) ? names.get(project) : undefined);
  const everything = files.data ?? [];
  // The first file replaces the empty card (and the Add button it held) with the header's button: when the cursor was on the card's
  // button it is left on nothing, so it goes to the button that is there now. A cursor anywhere else stays where it is.
  const held = useRef(everything.length);
  useEffect(() => {
    const was = held.current;
    held.current = everything.length;
    const active = document.activeElement;
    if (was === 0 && everything.length > 0 && (!active || active === document.body) && !document.querySelector("[data-modal-open]")) addButton.current?.focus();
  }, [everything.length]);
  const shown = everything.filter((f) => onSide(sideOf(f.project), side.choice));
  const beside = useMediaQuery(PANE_QUERY);
  const ids = shown.map((f) => f.id);
  const pages = usePages({ keys: ids, waiting: !files.data });
  const choice = useListChoice({ keys: cut(ids, pages), beside, reset: side.choice });
  const selected = shown.find((f) => f.id === choice.chosen) ?? null;

  return (
    <section className="panel-section" aria-labelledby="files-title">
      <PageHeader
        id="files-title"
        title={t("files.title")}
        // The one Add button is in the header in every state: loading, failed, empty and full.
        primary={
          <Button variant="primary" ref={addButton} onClick={() => setAdding(true)}>
            {t("files.add")}
          </Button>
        }
      />
      <ListDetail
        title={selected?.name ?? ""}
        detailKey={selected?.id}
        onClose={choice.close}
        detail={selected ? <FileDetail file={selected} project={placeOf(selected.project)} side={!!selected.project && sides.has(selected.project)} earlier={everything.find((f) => f.id === selected.replaces)?.name} /> : null}
      >
        <ListState query={files} failed={t("files.load_failed")} row={{ lead: false, framed: true }}>
          {() =>
            everything.length === 0 ? (
              // The empty page is its own drop target: a file dropped anywhere on the card is the one the Add form opens with.
              <div
                data-empty-drop=""
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  const chosen = e.dataTransfer?.files?.[0] ?? null;
                  setDropped(chosen);
                  if (chosen) setAdding(true);
                }}
              >
                <EmptyState card text={t("files.empty")} action={{ label: t("files.add"), onClick: () => setAdding(true) }} />
              </div>
            ) : shown.length === 0 ? (
              <FilteredEmpty text={t("sides.empty.files", { side: side.named })} label={t("sides.empty.show_all")} onClear={() => side.set("all")} />
            ) : (
              <Paged by={pages} label={t("files.title")}>
              <RowList>
                {cut(shown, pages).map((file) => (
                  <FileRow key={file.id} file={file} project={placeOf(file.project)} side={!!file.project && sides.has(file.project)} choice={choice} kinds={new Set(shown.map((f) => f.kind_label)).size > 1} everySide={side.choice !== "all" && !sideOf(file.project)} />
                ))}
              </RowList>
              </Paged>
            )
          }
        </ListState>
      </ListDetail>
      {adding && (
        <AddFile
          initial={dropped}
          onClose={() => {
            setAdding(false);
            setDropped(null);
            restoreFocus(() => addButton.current ?? document.querySelector<HTMLElement>("[data-empty-drop] button"));
          }}
        />
      )}
    </section>
  );
}

/** `kinds`: the list holds more than one kind of file, so each row says its own; a list of one kind says nothing on any row. */
function FileRow(props: { file: S["FileView"]; project?: string; side?: boolean; choice: ListChoice; kinds?: boolean; everySide?: boolean }) {
  const { t } = useWords();
  const size = useSize();
  const { file, choice } = props;
  const ref = useRef<HTMLLIElement>(null);
  const actions = usePluginActions("file", file.id);
  const { start, review } = useActionReview();
  const titleId = `file-${file.id}`;
  const edits = useFileEdits(file);
  const menu: MenuAction[] = [
    ...(actions.data ?? []).map((action) => ({
      id: action.name,
      label: action.label,
      run: () => start(action, { kind: "file", id: file.id }, () => ref.current?.querySelector<HTMLElement>("button.more")),
    })),
    ...edits.entries,
  ];
  const facts = [
    size(file.size),
    ...(props.project ? [props.side ? t("place.option_side", { side: props.project }) : t("files.in_project", { project: props.project })] : []),
    // Under one side's filter a file that is on no side says so, so it is never read as that side's own.
    ...(props.everySide ? [t("queue.every_side")] : []),
    t("files.added_on", { when: day(file.added_at) }),
  ];
  return (
    <ExpandableRow
      ref={ref}
      aria-labelledby={titleId}
      {...choice.rowProps(file.id)}
      pill={props.kinds ? <Pill>{file.kind_label}</Pill> : undefined}
      title={file.name}
      titleId={titleId}
      metaLines={[facts.join(" · "), file.description || null, file.origin === "tool" ? <Pill tone="warn">{t("files.untrusted")}</Pill> : null]}
      expand={{ expanded: choice.chosen === file.id, onToggle: () => choice.choose(file.id) }}
      primary={
        <ButtonLink
          variant="primary"
          data-key="primary"
          href={api.fileContent(file.id)}
          onClick={openFile(api.fileContent(file.id), file.name, IMAGE_TYPES.includes(file.media_type))}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={t("files.open_named", { name: file.name })}
        >
          {t("files.open")}
        </ButtonLink>
      }
      menu={<RowMenu label={file.name} actions={menu} />}
    >
      {edits.form}
      {review}
    </ExpandableRow>
  );
}

/** The details of one file: a preview, where it came from and what refers to it. Nothing is drawn as a page: a picture is
 * shown as a picture, text as plain text, and anything else is only offered to open. */
function FileDetail(props: { file: S["FileView"]; project?: string; side?: boolean; earlier?: string }) {
  const { t } = useWords();
  const size = useSize();
  const { file } = props;
  const used = useQuery({ queryKey: ["file-used-by", file.id], queryFn: () => api.fileUsedBy(file.id) });
  const facts: Array<[string, string]> = [
    [t("files.detail.kind"), file.kind_label],
    [t("files.detail.size"), size(file.size)],
    ...(props.project ? ([[t("files.detail.project"), props.side ? t("files.detail.side_value", { side: props.project }) : props.project]] as Array<[string, string]>) : []),
  ];
  return (
    <>
      {file.description && (
        <section aria-labelledby={`file-${file.id}-about`}>
          <h3 id={`file-${file.id}-about`}>{t("files.detail.about")}</h3>
          <p>{file.description}</p>
        </section>
      )}
      <section aria-labelledby={`file-${file.id}-preview`}>
        <h3 id={`file-${file.id}-preview`}>{t("files.detail.preview")}</h3>
        <Preview file={file} />
      </section>
      <section aria-labelledby={`file-${file.id}-from`}>
        <h3 id={`file-${file.id}-from`}>{t("files.detail.from")}</h3>
        <p>{t(file.origin === "tool" ? "files.detail.from_tool" : "files.detail.from_you", { when: day(file.added_at) })}</p>
        {file.origin === "tool" && <p className="hint">{t("files.detail.from_tool_hint")}</p>}
        {props.earlier && <p>{t("files.detail.replaces", { name: props.earlier })}</p>}
        <DefinitionList>
          {facts.map(([label, value]) => (
            <Definition key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </Definition>
          ))}
        </DefinitionList>
      </section>
      <section aria-labelledby={`file-${file.id}-refers`}>
        <h3 id={`file-${file.id}-refers`}>{t("files.detail.refers")}</h3>
        {used.isPending ? (
          <Skeleton />
        ) : used.isError ? (
          <p className="hint">{t("files.detail.refers_failed")}</p>
        ) : used.data.items.length === 0 ? (
          <p className="hint">{t("files.detail.refers_none")}</p>
        ) : (
          <RowList>
            {used.data.items.map((use) => (
              <Row
                key={`${use.kind}:${use.id}`}
                title={<a href={viewHref(recordView(use.kind, use.id))}>{t("files.detail.refers_item", { kind: use.kind_label, label: use.label })}</a>}
              />
            ))}
          </RowList>
        )}
      </section>
      <Actions align="end">
        <ButtonLink variant="primary" href={api.fileContent(file.id)} onClick={openFile(api.fileContent(file.id), file.name, IMAGE_TYPES.includes(file.media_type))} target="_blank" rel="noopener noreferrer" aria-label={t("files.open_named", { name: file.name })}>
          {t("files.open")}
        </ButtonLink>
      </Actions>
    </>
  );
}

function Preview(props: { file: S["FileView"] }) {
  const { t } = useWords();
  const { file } = props;
  const isText = TEXT_TYPES.includes(file.media_type);
  const text = useQuery({
    queryKey: ["file-text", file.id, file.version],
    queryFn: async () => {
      return fetchText(api.fileContent(file.id));
    },
    enabled: isText,
    retry: false,
  });
  if (IMAGE_TYPES.includes(file.media_type)) {
    return <AuthImage className="file-preview" src={api.fileContent(file.id)} alt={t("files.detail.preview_alt", { name: file.name })} />;
  }
  if (isText) {
    if (text.isPending) return <Skeleton />;
    if (text.isError) return <p className="hint">{t("files.detail.no_preview")}</p>;
    const whole = text.data;
    return (
      <>
        <pre className="file-preview" tabIndex={0}>
          {whole.length > PREVIEW_CHARS ? `${whole.slice(0, PREVIEW_CHARS)}…` : whole}
        </pre>
        {whole.length > PREVIEW_CHARS && <p className="hint">{t("files.detail.preview_more")}</p>}
      </>
    );
  }
  return <p className="hint">{t("files.detail.no_preview")}</p>;
}
