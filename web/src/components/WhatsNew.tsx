// What's new (design 7.0, S-3233): one page, in the shared dialog, with what the version the person now has brought them. It opens by
// itself once after an upgrade, when Today opens and nothing else is open or asked of the person (`WhatsNewWelcome`), and again from
// Help or Today's line about the update. Its words are the highlights the app was installed with, so nothing is fetched from the web.
import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { Heading } from "react-aria-components";
import { api, type S } from "../lib/api";
import { monthDayYear } from "../lib/dates";
import { useQueue } from "../lib/today";
import { somethingOpen, writing } from "../lib/whats-new";
import { useWords } from "../lib/wording";
import { isWarning } from "../shell/HeldLines";
import { Button, ButtonLink } from "../ui/Button";
import { Icon } from "../ui/Icon";
import markDay from "../assets/brand/mark-day.svg?inline";
import markNight from "../assets/brand/mark-night.svg?inline";
import { DialogFooter, ModalPanel } from "./ModalPanel";
import { domainOf } from "./SafeText";
import styles from "./WhatsNew.module.css";

type Release = S["WhatsNewRelease"];

/** Each version's highlights, newest first, under the newest one's name. */
export function WhatsNew(props: { releases: Release[]; page?: string | null; onClose: () => void }) {
  const { t } = useWords();
  const [newest, ...earlier] = props.releases;
  const domain = props.page ? domainOf(props.page) : null;
  const named = (release: Release) => t("whats_new.version", { app: t("app.name"), version: release.version });
  return (
    <ModalPanel titleId="whats-new-title" onClose={props.onClose} dismissable roomy>
      <header className={styles.head}>
        <img className={`${styles.mark} ${styles.markDay}`} src={markDay} alt="" data-brand-mark="day" />
        <img className={`${styles.mark} ${styles.markNight}`} src={markNight} alt="" data-brand-mark="night" />
        <div className={styles.names}>
          <p className={styles.kicker}>{t("whats_new.title")}</p>
          <Heading slot="title" id="whats-new-title" className={styles.title}>
            {named(newest)}
          </Heading>
        </div>
      </header>
      <Highlights release={newest} level={3} />
      {earlier.map((release) => (
        <section key={release.version} className={styles.earlier} aria-labelledby={`whats-new-${release.version}`}>
          <h3 id={`whats-new-${release.version}`} className={styles.version}>
            {named(release)}
            {release.date ? <span className={styles.date}>{monthDayYear(release.date)}</span> : null}
          </h3>
          <Highlights release={release} level={4} />
        </section>
      ))}
      <DialogFooter>
        {domain ? (
          <ButtonLink variant="quiet" href={props.page ?? ""} target="_blank" rel="noopener noreferrer" aria-label={`${t("whats_new.all_changes")}, ${t("queue.update.opens", { domain })}`}>
            {t("whats_new.all_changes")} <Icon name="external" size={14} />
          </ButtonLink>
        ) : null}
        <Button variant="primary" onClick={props.onClose}>
          {t("action.close")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  );
}

function Highlights(props: { release: Release; level: 3 | 4 }) {
  const Title = `h${props.level}` as const;
  return (
    <ul className={styles.list} role="list">
      {props.release.highlights.map((item) => (
        <li key={item.title} className={styles.item}>
          {item.picture ? <img className={styles.picture} src={item.picture.file} alt={item.picture.shows} /> : null}
          <Title className={styles.name}>{item.title}</Title>
          <p className={styles.words}>{item.words}</p>
        </li>
      ))}
    </ul>
  );
}

/** Opens the page by itself, once, as Today opens. It is decided one time for each opening of Today, when Today's lines have been read:
 * the page never comes up later over something the person has started on, and Today's line about the update stays instead. */
export function WhatsNewWelcome(props: {
  /** Something of the app's own is open beside Today or over it (Hand in, Ask, a form from Help). */
  busy: boolean;
  onOpen: () => void;
}) {
  const news = useQuery({ queryKey: ["whats-new"], queryFn: api.whatsNew });
  const queue = useQueue();
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  const decided = useRef(false);
  const started = useRef(false);
  useEffect(() => {
    const press = () => void (started.current = true);
    window.addEventListener("pointerdown", press, true);
    window.addEventListener("keydown", press, true);
    return () => {
      window.removeEventListener("pointerdown", press, true);
      window.removeEventListener("keydown", press, true);
    };
  }, []);
  const ready = [news, queue, setup].every((read) => read.isSuccess && !read.isFetching);
  useEffect(() => {
    if (!ready || decided.current) return;
    decided.current = true;
    if (!news.data?.show.length || props.busy || started.current || setup.data?.walkthrough?.open) return;
    if ((queue.data ?? []).some(isWarning) || somethingOpen() || writing(document.getElementById("main") ?? document)) return;
    props.onOpen();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready]);
  return null;
}
