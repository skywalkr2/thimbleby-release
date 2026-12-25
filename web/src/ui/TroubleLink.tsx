// The way to the user guide's section on what to do when something goes wrong: a plain link, so it opens in this tab, in a
// new one, or from a line that is not a menu. Lines that say something failed (a screen that couldn't load, an AI account
// that refused its key) end with it, so the help written for that moment is one click away, free and offline.
import { guideView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";

/** The id of the user guide's section on what to do when something goes wrong (made from its title on the server). */
export const TROUBLE_SECTION = "when-something-goes-wrong";

export function TroubleLink() {
  const { t } = useWords();
  return (
    <a href={viewHref(guideView(TROUBLE_SECTION))} data-trouble-link="">
      {t("guide.when_wrong")}
    </a>
  );
}
