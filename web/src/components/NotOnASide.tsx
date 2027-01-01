// The question of which side something is on, asked where the person meets it (design 7.14): on the row of a to-do or a question in
// To-dos, and on the details of either, of a fact or of a note. It is the same question as in the list at the top of Projects and on
// Today: all of them read one list and file through one act, so an answer in any place answers it in all of them. Nothing is asked
// of a person with one place to put things, nor of what already has its place.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../lib/api";
import { useWords } from "../lib/wording";
import { Pill } from "../ui/Pill";
import { FileButtons, FilePicker, useSideChoices } from "./Unfiled";
import styles from "./NotOnASide.module.css";

export function NotOnASide(props: { kind: string; id: string }) {
  const { t } = useWords();
  const unfiled = useQuery({ queryKey: ["unfiled"], queryFn: api.unfiled });
  const places = useSideChoices();
  const [filing, setFiling] = useState(false);
  const item = (unfiled.data?.items ?? []).find((i) => i.kind === props.kind && i.id === props.id);
  if (!item || places.length < 2) return null;
  return (
    <div className={styles.ask} role="group" aria-label={t("unfiled.title.side")} data-not-on-a-side="">
      <Pill tone="need">{t("unfiled.title.side")}</Pill>
      <FileButtons item={item} open={filing} onOpen={setFiling} />
      {filing && <FilePicker item={item} onFiled={() => setFiling(false)} />}
    </div>
  );
}
