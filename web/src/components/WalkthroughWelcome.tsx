// The top of the walkthrough's first screen (design 7.8): the app's name line and what the assistant does, then the name and
// time zone form below it. It is no screen of its own and nothing about it is counted.
import { useWords } from "../lib/wording";
import styles from "./Walkthrough.module.css";

export function WalkthroughWelcome() {
  const { t } = useWords();
  return (
    <>
      <p className={styles.brandLine} data-brand-line="">
        {t("walkthrough.welcome.brand_line")}
      </p>
      <p className={styles.lead}>{t("walkthrough.welcome.line")}</p>
    </>
  );
}
