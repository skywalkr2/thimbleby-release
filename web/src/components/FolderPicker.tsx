// Picking a folder, or a file, on this computer from a list (design 7.8): open a folder to look inside, go up, use the one
// shown; to pick a file, choose it from the list. Above the home folder is the computer's top level, which lists the home
// folder and the other drives (a USB drive, a second disk, a network share) to start down from. Only offered when the app runs on the person's own computer; the server
// refuses to list folders otherwise.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { Button as AriaButton, Heading } from "react-aria-components";
import { api, ApiError } from "../lib/api";
import { problemText } from "../lib/problem";
import { useWords } from "../lib/wording";
import { ModalPanel, DialogFooter } from "./ModalPanel";
import { Skeleton } from "../ui/Skeleton";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { Actions } from "../ui/Actions";
import { FormField } from "../ui/FormField";
import { useIsCut } from "../ui/ClampedText";
import { Icon } from "../ui/Icon";
import { Tooltip } from "../ui/Tooltip";

/** One folder (or drive) in the list: a row with a folder's mark that opens it. Its name keeps to one line, and one that is cut
 * shows whole on hover and while the row has the cursor. */
function FolderRow(props: { name: string; onOpen: () => void }) {
  const words = useRef<HTMLSpanElement>(null);
  const cut = useIsCut(words, props.name);
  return (
    <Tooltip text={props.name} off={!cut}>
      <AriaButton className="folder-row" onPress={props.onOpen}>
        <Icon name="folder" size={18} />
        <span ref={words}>{props.name}</span>
      </AriaButton>
    </Tooltip>
  );
}

/** A folder's address inside another, using the separator the address already uses. */
export function joinPath(base: string, name: string): string {
  const sep = base.includes("\\") && !base.includes("/") ? "\\" : "/";
  return base.endsWith(sep) ? `${base}${name}` : `${base}${sep}${name}`;
}

/** Where a file picker starts: the folder a chosen file is in, else (for a folder) the one given. */
function startFolder(start: string | undefined, picksFile: boolean): string | undefined {
  const given = start?.trim();
  if (!given) return undefined;
  if (!picksFile) return given;
  const cut = Math.max(given.lastIndexOf("/"), given.lastIndexOf("\\"));
  return cut > 0 ? given.slice(0, cut) : undefined;
}

/** Whether this app can list folders here. It can't when hosted; callers then offer a typed path and say nothing about it. */
export function useFolderListing(enabled = true): boolean {
  const probe = useQuery({ queryKey: ["folders", ""], queryFn: () => api.folders(), retry: false, enabled });
  return enabled && !probe.isError;
}

/** With `files` (the endings of the files wanted, such as ".ics") it picks a file rather than a folder. */
export function FolderPicker(props: { start?: string; files?: string[]; onPick: (path: string) => void; onClose: () => void }) {
  const { t } = useWords();
  const titleId = useId();
  const picksFile = props.files !== undefined;
  // A file already chosen starts the list in the folder it is in.
  const [path, setPathOnly] = useState<string | undefined>(startFolder(props.start, picksFile));
  // The top level: the home folder and the other drives. Opening any folder leaves it.
  const [top, setTop] = useState(false);
  const setPath = (next: string | undefined) => {
    setTop(false);
    setPathOnly(next);
  };
  const folders = useQuery({
    queryKey: ["folders", top ? "" : (path ?? ""), picksFile ? (props.files ?? []).join(",") : "", top ? "top" : ""],
    queryFn: () => api.folders(top ? undefined : path, props.files, top),
    retry: false,
  });
  const atTop = !!folders.data?.top;
  const here = folders.data ? (atTop ? ":top" : folders.data.path) : undefined;
  const heading = useRef<HTMLParagraphElement>(null);
  const moved = useRef(false);
  // After opening a folder, focus goes to the line naming where you are, so it is read out and the list is next.
  useEffect(() => {
    if (!here) return;
    if (moved.current) heading.current?.focus();
    moved.current = true;
  }, [here]);

  // The form for a new folder, opened by the person: the cursor starts in its field.
  const [naming, setNaming] = useState(false);
  const [newName, setNewName] = useState("");
  const [makeProblem, setMakeProblem] = useState("");
  const nameField = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (naming) nameField.current?.focus();
  }, [naming]);
  const makeFolder = async () => {
    if (!folders.data) return;
    setMakeProblem("");
    try {
      const made = await api.makeFolder({ inside: folders.data.path, name: newName });
      setNaming(false);
      setNewName("");
      setPath(made.path);
    } catch (err) {
      setMakeProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    }
  };

  const problem =
    folders.error instanceof ApiError && folders.error.detail ? folders.error.detail : folders.isError ? t("folders.failed") : "";
  return (
    <ModalPanel titleId={titleId} onClose={props.onClose}>
      <Heading slot="title" id={titleId} level={2}>
        {t(picksFile ? "folders.file_title" : "folders.title")}
      </Heading>
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      {problem && path && (
        <Actions align="end">
          <Button onClick={() => setPath(undefined)}>
            {t("folders.start_over")}
          </Button>
        </Actions>
      )}
      {folders.isPending && <Skeleton />}
      {folders.data && (
        <>
          <div className="path" ref={heading} tabIndex={-1} data-folder-here="">
            <nav aria-label={t("folders.crumbs")}>
              <ol className="crumbs">
                <li key=":top">
                  {atTop ? (
                    <span aria-current="location">{t("folders.computer")}</span>
                  ) : (
                    <button type="button" className="link-button" onClick={() => setTop(true)}>
                      {t("folders.computer")}
                    </button>
                  )}
                </li>
                {(atTop ? [] : (folders.data.trail ?? [])).map((step, i, all) => (
                  <li key={step.path}>
                    {i === all.length - 1 ? (
                      <span aria-current="location">{step.home ? t("folders.home") : step.name}</span>
                    ) : (
                      <button type="button" className="link-button" onClick={() => setPath(step.path)}>
                        {step.home ? t("folders.home") : step.name}
                      </button>
                    )}
                  </li>
                ))}
              </ol>
            </nav>
          </div>
          <Actions align="end">
            {/* Up from the first step of the way down is the top level, where the other drives are. */}
            <Button disabled={atTop} onClick={() => (folders.data?.parent ? setPath(folders.data.parent) : setTop(true))}>
              {t("folders.up")}
            </Button>
            {!picksFile && (
              <Button onClick={() => setNaming(true)} disabled={naming || atTop}>
                {t("folders.new")}
              </Button>
            )}
          </Actions>
          {naming && (
            <form
              className="inline-field"
              onSubmit={(e) => {
                e.preventDefault();
                if (newName.trim()) void makeFolder();
              }}
            >
              <FormField id="folder-new-name" label={t("folders.new_name")}>
                <input
                  id="folder-new-name"
                  ref={nameField}
                  type="text"
                  value={newName}
                  maxLength={100}
                  autoComplete="off"
                  onChange={(e) => setNewName(e.target.value)}
                />
              </FormField>
              <Button variant="primary" type="submit" disabled={!newName.trim()}>
                {t("folders.new_make")}
              </Button>
              {makeProblem && (
                <p className="problem-note" role="alert">
                  {makeProblem}
                </p>
              )}
            </form>
          )}
          {atTop ? (
            <ul className="folder-list" aria-label={t("folders.places")} data-folder-places="">
              {(folders.data.places ?? []).map((place) => (
                <li key={`place:${place.path}`}>
                  <FolderRow name={place.home ? t("folders.home") : place.name} onOpen={() => setPath(place.path)} />
                </li>
              ))}
            </ul>
          ) : folders.data.folders.length === 0 && (!picksFile || (folders.data.files ?? []).length === 0) ? (
            <EmptyState text={t(picksFile ? "folders.no_files" : "folders.none")} />
          ) : (
            <ul className="folder-list">
              {folders.data.folders.map((name) => (
                <li key={`folder:${name}`}>
                  <FolderRow name={name} onOpen={() => setPath(joinPath(folders.data!.path, name))} />
                </li>
              ))}
              {picksFile &&
                (folders.data.files ?? []).map((name) => (
                  <li key={`file:${name}`}>
                    <Button size="sm" onClick={() => props.onPick(joinPath(folders.data!.path, name))}>
                      {t("folders.use_file", { name })}
                    </Button>
                  </li>
                ))}
            </ul>
          )}
        </>
      )}
      <DialogFooter>
        <Button variant="quiet" onClick={props.onClose}>
          {t("action.cancel")}
        </Button>
        {!picksFile && (
          <Button variant="primary" disabled={!folders.data || atTop} onClick={() => folders.data && !atTop && props.onPick(folders.data.path)}>
            {t("folders.use")}
          </Button>
        )}
      </DialogFooter>
    </ModalPanel>
  );
}
