// Passwords and codes (design 7.9), a section of Settings: one row for each the app keeps, the ones the person said and the ones
// it told by itself alike. A row says what it is for and where it stands; the value is asked for only when Show is pressed, and
// is let go when it is hidden again or the page is left. Changing one and saying it is none both act at once, with Undo.
import { useQuery } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";
import { api, ApiError, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { placeCursorNextFrame } from "../lib/cursor";
import { useLoadFailure } from "../lib/load-failure";
import { problemText } from "../lib/problem";
import { recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { AddressText } from "../ui/AddressText";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { LoadFailed } from "../ui/LoadFailed";
import { Row } from "../ui/Row";
import { RowBody } from "../ui/RowBody";
import { RowList } from "../ui/RowList";
import { Skeleton } from "../ui/Skeleton";
import { useRememberPassword } from "./RememberPassword";
import { RowMenu } from "./RowMenu";
import styles from "./RememberPassword.module.css";

type PasswordRow = S["PasswordRow"];

/** How many rows are shown before the rest come with a press. */
const ROWS_SHOWN = 20;

function OnePassword(props: { row: PasswordRow; onChange: () => void; onGone: () => void }) {
  const { t, has } = useWords();
  const act = useAct();
  const { row } = props;
  const body = useId();
  const [value, setValue] = useState<string | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const show = async () => {
    if (value !== null) {
      setValue(null);
      return;
    }
    if (busy) return;
    setBusy(true);
    setProblem("");
    try {
      setValue((await api.showPassword({ id: row.id, version: row.version })).value);
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setBusy(false);
    }
  };
  const notOne = async () => {
    const done = await act(
      () => api.notPassword({ id: row.id, version: row.version }),
      (result) => ({ message: t("passwords.not_one_done", { name: row.name }), undo: () => api.undo(result.changeset) }),
      undefined,
      { once: `passwords:not-one:${row.id}` },
    );
    if (done) props.onGone();
  };
  const where = row.where;
  const kind = where && has(`passwords.where.${where.kind}`) ? `passwords.where.${where.kind}` : "passwords.where.other";
  return (
    <Row
      title={<AddressText text={row.name} />}
      metaLines={[
        row.earlier ? t("passwords.old_one") : "",
        where ? (
          <>
            {t(kind)} <a href={viewHref(recordView(where.kind, where.id))}>{where.title || t("passwords.where.open")}</a>
          </>
        ) : (
          ""
        ),
      ]}
      primary={
        <Button size="sm" data-key="primary" loading={busy} aria-expanded={value !== null} aria-controls={value !== null ? body : undefined} aria-label={t(value === null ? "passwords.show_named" : "passwords.hide_named", { name: row.name })} onClick={() => void show()}>
          {t(value === null ? "passwords.show" : "passwords.hide")}
        </Button>
      }
      menu={
        <RowMenu
          label={row.name}
          actions={[
            { id: "change", label: t("passwords.change"), run: props.onChange },
            { id: "not-one", label: t("passwords.not_one"), run: () => void notOne() },
          ]}
        />
      }
    >
      {(value !== null || problem) && (
        <RowBody id={body}>
          {value !== null && (
            <p className={styles.value} role="status" data-password-value="">
              {value}
            </p>
          )}
          {problem && (
            <p className="problem-note" role="alert">
              {problem}
            </p>
          )}
        </RowBody>
      )}
    </Row>
  );
}

export function Passwords() {
  const { t, tn } = useWords();
  const list = useQuery({ queryKey: ["passwords"], queryFn: api.passwords });
  const failure = useLoadFailure(list);
  const [all, setAll] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const remember = useRememberPassword();
  const rows = list.data?.rows ?? [];
  const shown = all ? rows : rows.slice(0, ROWS_SHOWN);
  return (
    <section className="settings-group" aria-labelledby="settings-section-passwords" data-passwords="">
      <h2 id="settings-section-passwords" ref={heading} tabIndex={-1} data-section-heading="">
        {t("settings.section.passwords")}
      </h2>
      {failure.failed ? (
        <LoadFailed message={t("passwords.load_failed")} onRetry={() => void list.refetch()} />
      ) : list.isPending ? (
        <Skeleton />
      ) : rows.length === 0 ? (
        <EmptyState text={t("passwords.none")} action={{ label: t("passwords.remember"), onClick: () => remember.open() }} />
      ) : (
        <>
          <p className="hint">{t("passwords.intro")}</p>
          <Button className={styles.open} onClick={() => remember.open()} data-remember-password="">
            {t("passwords.remember")}
          </Button>
          <RowList aria-labelledby="settings-section-passwords">
            {shown.map((row) => (
              // Another version is another value: what was shown of the one before goes with it.
              <OnePassword
                key={`${row.id}:${row.version}`}
                row={row}
                onChange={() => remember.open({ how: "change", row })}
                onGone={() => placeCursorNextFrame(() => heading.current?.focus())}
              />
            ))}
          </RowList>
          {rows.length > shown.length && (
            <Button variant="quiet" className={styles.open} onClick={() => setAll(true)}>
              {tn("open.show_more", rows.length - shown.length)}
            </Button>
          )}
        </>
      )}
      {remember.form}
    </section>
  );
}
