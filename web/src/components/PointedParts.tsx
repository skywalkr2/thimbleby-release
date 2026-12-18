// The saved links and files a hand-in's or an ask's own words pointed at (design 6.25): each one read opens in the shared reader,
// and each one that couldn't be read is named as the person wrote it, with one plain reason and a Paste it control. When more
// than one file has the name, the files are offered by who sent them and when, and picking one asks again with that file.
import { useId } from "react";
import { useWords } from "../lib/wording";
import type { S } from "../lib/api";
import { Button } from "../ui/Button";
import { Actions } from "../ui/Actions";
import { SourceOpener } from "../ui/SourceReader";
import { requestPasteIt } from "../lib/paste-it";

type Pointed = S["PointedView"];
type Choice = S["PointedChoice"];

export function PointedParts(props: {
  pointed: Pointed;
  /** Paste it: open Hand in for the part written as `words`. */
  onPaste: (words: string) => void;
  /** Pick one of several same-named files: ask again with it. Left out where there is no question to ask again. */
  onPick?: (words: string, choice: Choice) => void;
}) {
  const choose = useId();
  const { t } = useWords();
  const { read, unread } = props.pointed;
  if (read.length === 0 && unread.length === 0) return null;
  return (
    <div className="pointed-parts" data-pointed-parts="">
      {read.length > 0 && (
        <div className="because">
          <span className="what">{t("pointed.read")}</span>
          <ul className="plain-list">
            {read.map((part) => (
              <li key={`${part.source}-${part.name ?? ""}`}>
                <SourceOpener source={part.source}>{part.name ?? part.title}</SourceOpener>
              </li>
            ))}
          </ul>
        </div>
      )}
      {unread.length > 0 && (
        <div className="because">
          <span className="what">{t("pointed.unread")}</span>
          <ul className="plain-list">
            {unread.map((gap, index) => (
              <li key={gap.words}>
                <span>{`“${gap.words}”`}</span>{" "}
                <span className="hint">{t(`pointed.reason.${gap.reason}`, { limit: String(gap.limit ?? "") })}</span>
                {gap.reason === "ambiguous" && gap.choices.length > 0 && props.onPick && (
                  <div className="choice" role="group" aria-labelledby={`${choose}-${index}`}>
                    <p className="hint" id={`${choose}-${index}`}>{t("pointed.choose")}</p>
                    <ul className="plain-list">
                      {gap.choices.map((choice) => {
                        const line = t(choice.sender ? "pointed.choice" : "pointed.choice_unknown", {
                          sender: choice.sender ?? "",
                          received: choice.received ?? "",
                        });
                        return (
                          <li key={choice.file}>
                            <span>{line}</span>{" "}
                            <Button variant="quiet" aria-label={t("pointed.use_named", { line })} onClick={() => props.onPick?.(gap.words, choice)}>
                              {t("pointed.use")}
                            </Button>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                )}
                <Actions>
                  <Button variant="quiet" aria-label={t("pointed.paste_named", { words: gap.words })} onClick={() => props.onPaste(gap.words)}>
                    {t("pointed.paste")}
                  </Button>
                </Actions>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/** What a question that came back open says about the person's answer: it points at something that couldn't be read, so the
 * question stays open and each such reference is named as written, with Paste it (which opens Hand in on the question's own
 * project). Nothing when the answer's references were all read. */
export function AnswerKeptOpen(props: { pointed?: Pointed | null }) {
  const { t } = useWords();
  const pointed = props.pointed;
  if (!pointed || pointed.unread.length === 0) return null;
  return (
    <div data-answer-kept-open="">
      <p className="hint">{t("pointed.kept_open")}</p>
      <PointedParts pointed={pointed} onPaste={(words) => requestPasteIt({ project: pointed.project ?? pointed.side, words })} />
    </div>
  );
}
