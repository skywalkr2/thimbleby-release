// Whose words a document holds (design 6.32, 7.18): the two answers to "Did you write this?", and the answers kept, which the
// person can remove in Knowledge. The answer acts at once, with Undo.
import { useQuery } from "@tanstack/react-query";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { cut, usePages } from "../lib/pages";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { LoadFailed } from "../ui/LoadFailed";
import { Paged } from "../ui/Pager";
import { Row } from "../ui/Row";
import { useLoadFailure } from "../lib/load-failure";
import styles from "./Knowledge.module.css";
import { undone } from "../lib/undo-outcome";

/** The two answers of the question, whose words the server gives (one file or several). */
export function DocumentAuthorAnswers(props: { question: Pick<S["FollowupQuestion"], "id" | "title" | "options"> }) {
  const { t, tn } = useWords();
  const act = useAct();
  const { question } = props;
  const answer = (who: "mine" | "theirs") =>
    act(
      () => api.documentAnswer(question.id, who),
      (done) => ({
        message: who === "theirs" ? t("documents.toast.theirs") : done.let_in > 0 ? tn("documents.toast.let_in", done.let_in) : t("documents.toast.mine"),
        undo: () => undone(api.documentAnswerUndo(question.id)),
      }),
      undefined,
      { once: `document-author:${question.id}` },
    );
  return (
    <Actions align="end" role="group" aria-label={question.title} data-document-author="">
      {question.options.map((o) => (
        <Button key={o.id} size="sm" onClick={() => void answer(o.id === "mine" ? "mine" : "theirs")}>
          {o.name}
        </Button>
      ))}
    </Actions>
  );
}

export const useKeptDocuments = () => useQuery({ queryKey: ["knowledge", "documents"], queryFn: api.knowledgeDocuments });

/** What the person answered before, each with Remove: later files are then asked about again. */
export function KeptDocuments(props: { onActed: () => void }) {
  const { t, tn } = useWords();
  const act = useAct();
  const kept = useKeptDocuments();
  const { failed } = useLoadFailure(kept);
  const pages = usePages({ total: kept.data?.length ?? 0, name: "documents", waiting: !kept.data });
  if (!failed && !kept.data?.length) return null;
  const remove = async (id: string) => {
    await act(
      () => api.documentRemove(id),
      () => ({ message: t("documents.toast.removed"), undo: () => undone(api.documentPutBack(id)) }),
      undefined,
      { once: `document-author:${id}` },
    );
    props.onActed();
  };
  const said = (row: S["DocumentAuthorView"]) => {
    const who = row.mine ? "mine" : "theirs";
    if (row.name) return t(`documents.kept.name.${who}`, { name: row.name });
    const [first = ""] = row.files;
    return row.files.length > 1 ? tn(`documents.kept.files.${who}`, row.files.length - 1, { file: first }) : t(`documents.kept.file.${who}`, { file: first });
  };
  return (
    <section className={styles.part} aria-labelledby="knowledge-documents">
      <h2 id="knowledge-documents">{t("documents.kept.title")}</h2>
      {failed ? (
        <LoadFailed message={t("documents.kept.load_failed")} onRetry={() => void kept.refetch()} />
      ) : (
        <>
          <p className={styles.quiet}>{t("documents.kept.why")}</p>
          <Paged by={pages} label={t("documents.kept.title")}>
          <ul className={styles.list} aria-label={t("documents.kept.title")}>
            {cut(kept.data ?? [], pages).map((row) => (
              <Row
                key={row.id}
                title={said(row)}
                meta={t("documents.kept.from")}
                primary={
                  <Button size="sm" data-key="primary" aria-label={t("documents.kept.remove_named", { text: said(row) })} onClick={() => void remove(row.id)}>
                    {t("documents.kept.remove")}
                  </Button>
                }
              />
            ))}
          </ul>
          </Paged>
        </>
      )}
    </section>
  );
}
