// A to-do made while the app still asks who a name in it is: the name as the note or message writes it, that the app is asking, and the
// answer one press away. The same line on the to-do's page and under its row in the list.
import { useState } from "react";
import type { S } from "../lib/api";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { AskChooser } from "./AskChooser";

export function AskedWhoLine(props: { asked: S["AskedWho"] }) {
  const { t } = useWords();
  const [open, setOpen] = useState(false);
  const { asked } = props;
  return (
    <div data-asked-who={asked.part}>
      <p className="hint">
        {t(asked.part === "owner" ? "open.asked_who.owner" : "open.asked_who.to", { name: asked.name })}{" "}
        {!open && (
          <Button size="sm" aria-expanded={false} onClick={() => setOpen(true)}>
            {t("open.asked_who.answer", { name: asked.name })}
          </Button>
        )}
      </p>
      {open && <AskChooser ask={{ id: asked.question, about: "held-op", name: asked.name, options: asked.options }} />}
    </div>
  );
}
