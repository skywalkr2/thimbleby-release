// The way from Today to what the assistant did (design 7.7), by the name of the list it opens, Taken care of: the menu's "What the
// assistant did" counts something else, what waits to be looked at. One link in the line under the heading (on a line of its own on a phone), with how many things were done
// since the person last opened that list. The line may break before the separator and never after it, so none is left at a line's end. It asks for nothing, so it is never a line of the queue.
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useSideFilter } from "../lib/sides";
import { viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import styles from "./Today.module.css";

export function WhatWasDone() {
  const { t } = useWords();
  const { choice } = useSideFilter();
  const side = choice === "all" ? null : choice;
  const found = useQuery({ queryKey: ["handled", "work-new", side], queryFn: () => api.handledWorkNew(side) });
  if (!found.data) return null;
  const n = found.data.new;
  return (
    <span className={styles.done} data-what-was-done="">
      <span className={styles.doneDot}>{" ·\u00a0"}</span>
      <a href={viewHref("work/handled")}>{n > 0 ? t("today.done.new", { n }) : t("today.done")}</a>
    </span>
  );
}
