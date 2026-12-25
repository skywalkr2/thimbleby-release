// What the assistant did is one screen with three tabs (Since yesterday, Changes, Handled for you): one title, one tab row, and
// the chosen list under it with its own filters. Each tab keeps its own address, so a link from Today or from a record opens
// the right one.
import type { ReactNode } from "react";
import { useWords } from "../lib/wording";
import { toHash, type View } from "../lib/views";
import { HeaderEmbedded, PageHeader } from "../ui/PageHeader";
import { TabStrip } from "../ui/TabStrip";

export const DID_TABS = ["work/since", "work/changed", "work/handled"] as const;
export type DidTab = (typeof DID_TABS)[number];

const LABEL: Record<DidTab, string> = {
  "work/since": "did.tab.since",
  "work/changed": "did.tab.changes",
  "work/handled": "did.tab.handled",
};

export function DidScreen(props: { current: DidTab; children: ReactNode }) {
  const { t } = useWords();
  return (
    <section className="panel-section" aria-labelledby="did-title" data-did="">
      <PageHeader
        id="did-title"
        title={t("did.title")}
        tabs={
          <TabStrip
            label={t("did.tabs")}
            value={props.current}
            options={DID_TABS.map((view) => ({ value: view, label: t(LABEL[view]) }))}
            onChange={(view: View) => {
              window.location.hash = toHash(view);
            }}
          />
        }
      />
      <HeaderEmbedded.Provider value={true}>{props.children}</HeaderEmbedded.Provider>
    </section>
  );
}
