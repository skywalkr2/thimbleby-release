// The saved inputs a conversation drew on (design 6.25, "A conversation's sources"): the record's own input, the files and
// pictures sent with its messages and the parts it read, each with where it came from and its side, and Inspect source, which
// opens it read-only in the shared reader. Closing the reader puts the cursor back on the control that opened it and leaves the
// conversation exactly as it was, so what is staged to send is kept. Reading the list calls no AI account.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useSideFilter } from "../lib/sides";
import { useWords } from "../lib/wording";
import { SourceOpener } from "../ui/SourceReader";

export function ConversationSources(props: { kind: string; id: string; /** Changes when the conversation does, so the list is read again. */ version: string }) {
  const { t } = useWords();
  const filter = useSideFilter();
  const found = useQuery({
    queryKey: ["conversation-sources", props.kind, props.id, props.version],
    queryFn: () => api.conversationSources(props.kind, props.id),
    placeholderData: keepPreviousData,
  });
  const sources = found.data?.sources ?? [];
  if (sources.length === 0) return null;
  return (
    <section aria-label={t("conversation.sources.title")} data-conversation-sources="">
      <h3 className="what">{t("conversation.sources.title")}</h3>
      <ul className="plain-list">
        {sources.map((s) => (
          <li key={s.source}>
            <span>{s.title}</span>{" "}
            <span className="hint">
              {t(`conversation.sources.origin.${s.origin}`)}
              {s.side_name && filter.offered ? ` · ${t("conversation.sources.side", { side: s.side_name })}` : ""}
              {s.outside ? ` · ${t("conversation.work.outside")}` : ""}
            </span>{" "}
            <SourceOpener source={s.source}>
              {t("conversation.sources.inspect")}{" "}
              <span className="sr">{s.title}</span>
            </SourceOpener>
          </li>
        ))}
      </ul>
    </section>
  );
}
