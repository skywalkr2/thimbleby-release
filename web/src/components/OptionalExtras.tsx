// The optional extras of setup, kept in Settings (a starting template, a first note, an add-on's own steps): steps that never
// count toward finishing setup, listed under their name in a fold that stays closed until the person opens it.
import { useWords } from "../lib/wording";
import { useSides } from "../lib/sides";
import { StepList } from "./Welcome";
import styles from "./OptionalExtras.module.css";

export function OptionalExtras(props: { onOpenPeople: () => void; onOpenAddons: () => void; onHandIn: () => void; onChooseSource: (plugin: string | null) => void }) {
  const { t } = useWords();
  // A person with no side beside Personal is never offered the starting template for work.
  const { justMe } = useSides();
  return (
    <details className={`more-options ${styles.fold}`} data-extras-fold="">
      <summary>{t("walkthrough.extras.title")}</summary>
      <section className={styles.extras} aria-labelledby="optional-extras">
        <h4 id="optional-extras" className="sr">
          {t("walkthrough.extras.title")}
        </h4>
        <p className="hint">{t("walkthrough.extras.why")}</p>
        {/* A mail add-on's own steps stand on setup's mail screen; here they have a place once setup is finished. */}
        <StepList include={(s) => (s.group === "done" && !(justMe && s.id === "template")) || (s.group === "mail" && !!s.plugin && !s.sign_in)} {...props} />
      </section>
    </details>
  );
}
