// Knowledge, Words and what they mean (design 7.18): the person's words and the ones learned, with what each means here, which includes the answers to "What
// does X mean here?". They are listed A to Z, or newest first by one press. An entry is a row with its meaning and Stop using, like anything else in use. A word is added from the
// two boxes: with a meaning it is a glossary entry in the person's words, active at once; with no meaning it is only added to
// the words the assistant never asks about (`language.known_terms`), saved at once with the same read-back and Undo as on
// Settings. Case is ignored.
import { useId, useRef, useState, type ReactNode } from "react";
import { clearIfUnchanged } from "../lib/clear-if-unchanged";
import { useKnowledgeActs } from "../lib/knowledge-acts";
import { seenWords, usedWords, type Item } from "../lib/knowledge";
import { useSettingEdits } from "../lib/use-setting-edits";
import { ordered, useWordOrder } from "../lib/word-order";
import { cut, usePages } from "../lib/pages";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Paged } from "../ui/Pager";
import { Row } from "../ui/Row";
import styles from "./Knowledge.module.css";

const KEY = "language.known_terms";
const tidy = (text: string) => text.split(/\s+/).filter(Boolean).join(" ");

export function Glossary(props: {
  entries: Item[];
  now: Date;
  onActed: () => void;
  /** "That's wrong" on a word, and what stands in its place after it (nothing while the word itself does). */
  wrong: (entry: Item) => Promise<unknown>;
  instead: (entry: Item) => ReactNode;
}) {
  const words = useWords();
  const { t } = words;
  const acts = useKnowledgeActs();
  const edit = useSettingEdits();
  const [order, setOrder] = useWordOrder();
  const [typed, setTyped] = useState("");
  const [meant, setMeant] = useState("");
  const id = useId();
  const item = edit.item(KEY);
  const plain = item && Array.isArray(item.value) ? item.value.map(String) : [];
  const pages = usePages({ total: props.entries.length, name: "words", reset: order });
  const plainPages = usePages({ total: plain.length, name: "plain", waiting: !item });
  const locked = !!item && (item.locked || !item.editable);
  const word = tidy(typed);
  const meaning = tidy(meant);
  const lower = word.toLowerCase();
  const known = props.entries.some((e) => e.term.toLowerCase() === lower) || plain.some((w) => w.toLowerCase() === lower);
  // With no meaning a word can only go to the words never asked about, which needs that setting.
  const cannot = !meaning && (!item || locked);
  // A word is added to or taken out of the list as it is when the save's turn comes, never sent with the list as it was drawn.
  const changeWords = (how: (now: string[]) => string[], message: string) =>
    item ? edit.change(KEY, (now) => how(Array.isArray(now) ? now.map(String) : []), message) : Promise.resolve(false);
  // A second press (or Enter) while the word is being saved sends nothing: one word is added once.
  const adding = useRef(false);
  const add = async () => {
    if (!word || known || cannot || adding.current) return;
    adding.current = true;
    try {
      const saved = meaning ? (await acts.addTerm(word, meaning)) !== undefined : await changeWords((now) => (now.some((w) => w.toLowerCase() === lower) ? now : [...now, word]), t("knowledge.words.added", { word }));
      if (saved) {
        // Only what still holds the word that was saved is emptied: the next one may be typed already.
        clearIfUnchanged(setTyped, typed);
        clearIfUnchanged(setMeant, meant);
        props.onActed();
      }
    } finally {
      adding.current = false;
    }
  };
  const problem = edit.problems[KEY];
  return (
    <section className={styles.words} aria-labelledby={`${id}-title`}>
      <div className={styles.wordsHead}>
        <h2 id={`${id}-title`}>{t("knowledge.words.title")}</h2>
        {props.entries.length > 1 && (
          <Button variant="quiet" size="sm" onClick={() => setOrder(order === "name" ? "newest" : "name")}>
            {t(order === "name" ? "knowledge.words.newest" : "knowledge.words.by_name")}
          </Button>
        )}
      </div>
      {props.entries.length > 0 && (
        <Paged by={pages} label={t("knowledge.words.list_label")}>
        <ul className={styles.list} aria-label={t("knowledge.words.list_label")}>
          {cut(ordered(props.entries, order), pages).map((entry) => props.instead(entry) ?? (
            <Row
              key={entry.id}
              title={entry.term || entry.text}
              meta={[entry.meaning === entry.term ? "" : entry.meaning, t(`knowledge.from.${entry.learnedFrom}`), seenWords(entry, words), usedWords(entry, props.now, words)].filter(Boolean).join(" · ")}
              primary={
                entry.activated ? (
                  <Button
                    size="sm"
                    data-key="primary"
                    aria-label={t("knowledge.wrong_named", { text: entry.term || entry.text })}
                    onClick={() => void props.wrong(entry)}
                  >
                    {t("knowledge.wrong")}
                  </Button>
                ) : (
                  <Button
                    size="sm"
                    data-key="primary"
                    aria-label={t("knowledge.words.stop_named", { word: entry.term || entry.text })}
                    onClick={() => void acts.retire(entry).then(props.onActed)}
                  >
                    {t("knowledge.retire")}
                  </Button>
                )
              }
            />
          ))}
        </ul>
        </Paged>
      )}
      {plain.length > 0 && (
        <>
          <h3>{t("knowledge.words.plain_title")}</h3>
          <Paged by={plainPages} label={t("knowledge.words.plain_title")}>
          <ul className="plain-list" aria-label={t("knowledge.words.plain_title")}>
            {cut(plain, plainPages).map((w) => (
              <li key={w} className="inline-field" data-page-row="">
                <span>{w}</span>
                <Button variant="quiet" size="sm"
                  disabled={locked}
                  aria-label={t("knowledge.words.remove_named", { word: w })}
                  onClick={() =>
                    void changeWords(
                      (now) => now.filter((x) => x !== w),
                      t("knowledge.words.removed", { word: w }),
                    )
                  }
                >
                  {t("knowledge.words.remove")}
                </Button>
              </li>
            ))}
          </ul>
          </Paged>
        </>
      )}
      <form
        className={styles.addrow}
        onSubmit={(e) => {
          e.preventDefault();
          void add();
        }}
      >
        <label className="sr" htmlFor={`${id}-word`}>
          {t("knowledge.words.word")}
        </label>
        <input id={`${id}-word`} type="text" value={typed} autoComplete="off" placeholder={t("knowledge.words.word_placeholder")} onChange={(e) => setTyped(e.target.value)} />
        <label className="sr" htmlFor={`${id}-meaning`}>
          {t("knowledge.words.meaning")}
        </label>
        <input
          id={`${id}-meaning`}
          type="text"
          value={meant}
          autoComplete="off"
          placeholder={t("knowledge.words.meaning_placeholder")}
          title={t("knowledge.words.meaning_title")}
          onChange={(e) => setMeant(e.target.value)}
        />
        <Button type="submit" disabled={!word || known || cannot} reason={!word ? t("knowledge.words.reason") : undefined}>
          {t("knowledge.words.add")}
        </Button>
      </form>
      {known && word && <p className="hint">{t("knowledge.words.known", { word })}</p>}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
    </section>
  );
}
