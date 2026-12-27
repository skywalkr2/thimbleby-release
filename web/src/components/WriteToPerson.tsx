// "Draft a message" on a person's page (design 7.14): one box for what to say, the draft shown there once it is written, with the
// same Copy, Change and Review before sending as anywhere a message waits. What already waits for them in Follow-ups is offered first.
// The words go in as the person's own note, so the draft is made from what is known on the side it is for, and nothing is sent.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { useAct } from "../lib/act";
import { showInOutgoing, useWaitingActs } from "../lib/acts";
import { api, type S } from "../lib/api";
import { useHandedToast, useWaitsForStart, type Waits } from "../lib/handed-toast";
import { revealOrKeep } from "../lib/reveal";
import { useSides } from "../lib/sides";
import { toHash } from "../lib/views";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import { useOwnRequests } from "./HandIn";
import { OutgoingDetail } from "./OutgoingDetail";

const LOOK_EVERY_MS = 4000;

export function WriteToPerson(props: { person: S["PersonView"]; onClose: () => void }) {
  const { t, tn } = useWords();
  const { person } = props;
  const base = useId();
  const box = useRef<HTMLTextAreaElement>(null);
  const [what, setWhat] = useState("");
  const [asked, setAsked] = useState<string | null>(null);
  const [held, setHeld] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const act = useAct();
  const own = useOwnRequests();
  const waitsForStart = useWaitsForStart();
  const toast = useHandedToast();
  const { personal, sides } = useSides();
  // The side it is for: the one they are on, or a pick among theirs; for somebody on none, among all of the person's own.
  const all = [...sides.map((s) => ({ id: s.project, name: s.name })), ...(personal ? [{ id: personal, name: t("sides.filter.personal") }] : [])];
  const theirs = all.filter((s) => (person.sides ?? []).includes(s.id));
  const choices = theirs.length > 0 ? theirs : all;
  const [picked, setPicked] = useState("");
  const side = choices.length === 1 ? choices[0].id : picked;
  const followups = useQuery({ queryKey: ["followups"], queryFn: api.followups });
  const waiting = (followups.data ?? []).filter((x) => x.person === person.id).reduce((n, x) => n + x.questions.length + x.actions.length, 0);
  useEffect(() => {
    // After the press that opened it has settled, so the browser's own focus change can't take the cursor back.
    const timer = window.setTimeout(() => box.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, []);
  const missing = !what.trim() ? t("person.write.empty") : choices.length > 1 && !side ? t("person.write.no_side") : undefined;
  const ask = async () => {
    if (missing || busy) return;
    setBusy(true);
    let waits: Waits = false;
    const made = await act(
      async () => {
        const handed = await api.handInSheet({ note: t("person.write.asks", { name: person.name, what: what.trim() }), pasted: "", ...(side ? { project: side } : {}) }, []);
        if (handed.request) waits = await waitsForStart();
        return handed;
      },
      () => {
        const said = toast(waits, t("toast.handed_in"), t("toast.handed_in_waiting"));
        setHeld(waits ? String(said.message) : null);
        return said;
      },
    );
    setBusy(false);
    if (!made?.request) return;
    own.add(made.request);
    setAsked(made.request);
  };
  return (
    <section
      className="answer-form"
      aria-label={t("person.draft")}
      data-write-to=""
      onKeyDown={(e) => {
        if (e.key === "Escape" && !e.defaultPrevented && !what.trim()) props.onClose();
      }}
    >
      {waiting > 0 && !asked && (
        <p data-already-waiting="">
          {tn("person.write.waiting", waiting, { name: person.name })}{" "}
          <Button size="sm" onClick={() => { if (!revealOrKeep("person", person.id)) window.location.hash = toHash("work/followups"); }}>
            {t("person.write.open_waiting")}
          </Button>
        </p>
      )}
      {asked ? (
        <Drafted request={asked} waits={held} onClose={props.onClose} />
      ) : (
        <>
          <FormField id={`${base}-what`} label={t("person.write.what", { name: person.name })} hint={t("person.write.hint")}>
            {(id) => <textarea id={id} ref={box} rows={3} value={what} aria-describedby={`${id}-hint`} onChange={(e) => setWhat(e.target.value)} />}
          </FormField>
          {choices.length > 1 && (
            <FormField id={`${base}-side`} label={t("person.write.side")}>
              {(id) => (
                <Select id={id} value={picked} onChange={(e) => setPicked(e.target.value)}>
                  <option value="">{t("person.write.side_pick")}</option>
                  {choices.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </Select>
              )}
            </FormField>
          )}
          <Actions align="end">
            <Button variant="quiet" onClick={props.onClose}>
              {t("action.cancel")}
            </Button>
            <Button variant="primary" loading={busy} disabled={!!missing} reason={missing} onClick={() => void ask()}>
              {t("person.write.go")}
            </Button>
          </Actions>
        </>
      )}
    </section>
  );
}

/** What came of it: what it waits for before it can be written (`waits`), being written, ready to be read, the draft itself with its choices, or that none was made. */
function Drafted(props: { request: string; waits: string | null; onClose: () => void }) {
  const { t } = useWords();
  const act = useAct();
  const { data } = useQuery({
    queryKey: ["changes", "one", props.request],
    queryFn: () => api.change(props.request),
    retry: false,
    refetchInterval: (q) => (!q.state.data || q.state.data.state === "queued" || q.state.data.state === "running" ? LOOK_EVERY_MS : false),
  });
  const waitingActs = useWaitingActs();
  const [looked, setLooked] = useState(false);
  const cs = data?.changeset;
  const written = cs?.made?.find((m) => m.kind === "message");
  const message = written && waitingActs.data?.find((a) => a.id === written.id);
  const held = cs?.ops.find((op) => op.op === "act.draft" && op.status === "held");
  const close = (
    <Button variant="quiet" onClick={props.onClose}>
      {t("action.close")}
    </Button>
  );
  if (!data || data.state === "queued" || data.state === "running")
    return (
      <>
        <p role="status">{props.waits && data?.state !== "running" ? props.waits : t("person.write.writing")}</p>
        <Actions align="end">{close}</Actions>
      </>
    );
  if (message)
    return (
      <>
        <OutgoingDetail act={message} looked={looked} onLook={() => setLooked(true)} />
        <Actions align="end">{close}</Actions>
      </>
    );
  if (cs && held)
    return (
      <>
        <p role="status">{t("person.write.ready")}</p>
        <Actions align="end">
          {close}
          {/* The draft waits for the person's word before it is kept as a message of theirs; it is still not sent. */}
          <Button variant="primary" onClick={() => void act(() => api.release(cs.id, held.index))}>
            {t("person.write.read")}
          </Button>
        </Actions>
      </>
    );
  if (written && waitingActs.isPending) return null;
  return (
    <>
      <p role="status">{t(written ? "person.write.gone" : "person.write.not_made")}</p>
      <Actions align="end">
        {close}
        <Button
          onClick={() => {
            if (written) showInOutgoing(written.id);
            else if (!revealOrKeep("request", props.request)) window.location.hash = toHash("work/changed");
          }}
        >
          {t("person.write.see")}
        </Button>
      </Actions>
    </>
  );
}
