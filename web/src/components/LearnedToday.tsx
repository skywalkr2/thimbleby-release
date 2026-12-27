// Today's line for the people the assistant offers to add (design 6.22, 7.7). It opens its list: a row for each person, with
// Add to People as its one primary action and Not this one in its menu. What the assistant learned is in use at once and has
// no line here.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { day } from "../lib/dates";
import { useNotNow } from "../lib/not-now";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Drawer } from "../ui/Drawer";
import { Pill } from "../ui/Pill";
import { Row } from "../ui/Row";
import { Skeleton } from "../ui/Skeleton";
import { RowMenu } from "./RowMenu";
import styles from "./Learned.module.css";
import { EmptyState } from "../ui/EmptyState";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { undone, type Undone } from "../lib/undo-outcome";

/** The kind of queue line this draws: the people offered to add. */
export function isPeopleOffer(line: S["QueueLineView"]): boolean {
  return line.kind === "people_offers";
}

/** The line of the Today queue. The count comes from the queue; the list loads when it is opened. */
export function PeopleOffersLine(props: { line: S["QueueLineView"] }) {
  const { t, tn } = useWords();
  const { line } = props;
  const notNow = useNotNow();
  const [open, setOpen] = useState(false);
  return (
    <Row
      as="section"
      aria-label={t("learned.today.people.label")}
      data-queue-line={line.kind}
      pill={<Pill tone="need">{t("learned.today.people.label")}</Pill>}
      title={tn("learned.today.people", line.count)}
      primary={
        <Button size="sm" variant="primary" data-key="primary" onClick={() => setOpen(true)}>
          {t("learned.today.people.open")}
        </Button>
      }
      menu={
        <RowMenu
          label={t("learned.today.people.label")}
          actions={[{ id: "not-now", label: t("queue.notnow"), run: () => notNow(line.key, (put) => (put.until ? t("queue.backup.not_now_back", { day: day(put.until) }) : t("queue.notnow.done"))) }]}
        />
      }
    >
      {open && <PeopleDrawer onClose={() => setOpen(false)} />}
    </Row>
  );
}

function PeopleDrawer(props: { onClose: () => void }) {
  const { t } = useWords();
  const found = useQuery({ queryKey: ["people-offers"], queryFn: api.peopleOffers });
  const failure = useLoadFailure(found);
  const people = found.data?.people ?? [];
  const title = t("learned.people.title");
  return (
    <Drawer open title={title} onClose={props.onClose} wide>
      <div className={styles.review}>
        {failure.failed ? (
          <LoadFailed message={t("learned.load_failed")} onRetry={() => void found.refetch()} />
        ) : found.isPending ? (
          <Skeleton />
        ) : people.length === 0 ? (
          <EmptyState text={t("learned.people.empty")} />
        ) : (
          <ul className={styles.list} aria-label={title}>
            {people.map((o) => (
              <PersonOfferRow key={o.id} offer={o} />
            ))}
          </ul>
        )}
      </div>
    </Drawer>
  );
}

/** Someone offered for the people on file, one row for each person whatever offered them (design 6.22, 7.7): the weekly look
 * (Add to People adds them with the relation the offer gave and the sides their mail came from, in one change with Undo) or only the
 * messages that name them (the first held add is answered, and the server settles the other copies with it). A name that is
 * an organization on file is a business: its one answer says so and adds nobody. Nothing here calls anyone "a person". */
function PersonOfferRow(props: { offer: S["PersonOfferView"] }) {
  const { t, tn } = useWords();
  const act = useAct();
  const { offer } = props;
  const hold = offer.hold ?? null;
  // The offer's own answers are one change each; a person only messages name is answered as the held add, whose Undo is its own.
  const keep = () =>
    void act(
      async () => {
        if (!offer.offered) {
          await api.release(hold!.changeset, hold!.op);
          return (): Promise<Undone> => api.unreleaseOp(hold!.changeset, hold!.op);
        }
        const done = await api.keepPerson(offer.id);
        return (): Promise<Undone> => api.undo(done.changeset);
      },
      (undo) => ({ message: t("toast.person_kept", { name: offer.name }), undo }),
    );
  const leaveOut = (business: boolean) =>
    void act(
      async () => {
        if (!offer.offered) {
          await api.declineOp(hold!.changeset, hold!.op);
          return (): Promise<Undone> => undone(api.undeclineOp(hold!.changeset, hold!.op));
        }
        const done = await api.leavePersonOut(offer.id);
        return (): Promise<Undone> => api.undo(done.changeset);
      },
      (undo) => ({ message: t(business ? "toast.person_is_business" : "toast.person_left_out", { name: offer.name }), undo }),
    );
  const sides = offer.sides ?? [];
  const messages = offer.messages ?? [];
  const meta = [
    offer.relation ? t("learned.person.relation", { relation: offer.relation }) : "",
    sides.length ? t("learned.person.on_sides", { sides: sides.join(", ") }) : "",
    offer.count > 0 ? tn("learned.person.messages", offer.count) : "",
    offer.copies > 1 ? tn("learned.person.named_in", offer.copies) : "",
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <Row
      data-person-offer={offer.id}
      pill={offer.business ? <Pill>{t("learned.person.business_pill")}</Pill> : undefined}
      title={offer.name}
      meta={meta || undefined}
      primary={
        <Button size="sm" variant="primary" onClick={offer.business ? () => leaveOut(true) : keep}>
          {offer.business ? t("learned.person.business") : t("learned.person.keep")}
        </Button>
      }
      menu={<RowMenu label={offer.name} actions={[{ id: "not-this-one", label: t("learned.person.not_this_one"), run: () => leaveOut(false) }]} />}
    >
      <div className={styles.detail}>
        {offer.why && <p className={styles.summary}>{offer.why}</p>}
        {offer.group && <p className={styles.summary}>{t("learned.person.group", { group: offer.group })}</p>}
        {messages.length > 0 && (
          <p className={styles.summary}>{t("learned.person.from_messages", { titles: messages.join(", ") })}</p>
        )}
      </div>
    </Row>
  );
}
