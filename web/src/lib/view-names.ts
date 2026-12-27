// The plain name of a screen, for the way back that names where the person came from ("‹ Today"), and the list each kind of page
// belongs to, which a page opened directly (a link, a bookmark) goes back to.
import { briefingFormOf, recordView, type View } from "./views";

/** The wording key naming a screen, or null for one with no name of its own (a record's page, a setting). */
export function viewNameKey(view: View | null): string | null {
  switch (view && briefingFormOf(view) ? "briefing" : view) {
    case "today":
      return "nav.home";
    case "briefing":
      return "briefing.title";
    case "schedule":
      return "nav.schedule";
    case "work/changed":
    case "work/since":
    case "work/handled":
      return "nav.did";
    case "work/followups":
      return "followups.title";
    case "work/open":
      return "nav.open";
    case "work/stages":
      return "nav.stages";
    case "records/projects":
      return "nav.projects";
    case "records/people":
      return "nav.people";
    case "records/files":
      return "nav.files";
    case "records/notes":
      return "nav.notes";
    case "records/knowledge":
      return "nav.knowledge";
    default:
      return null;
  }
}

/** The list a kind of page belongs to: the view that lists it. A kind with no list of its own goes to Today. */
export const OWN_LIST: Record<string, View> = {
  project: "records/projects",
  organization: "records/people",
  person: "records/people",
  team: "records/people",
  action: "work/open",
  note: "records/notes",
  file: "records/files",
};

/** The wording key a way back to a screen names it by. A person with nothing beside Personal has no list of projects in their menu:
 * the address of that list shows Personal's page, so it is named Personal. */
export function backNameKey(view: View | null, sides: { justMe: boolean; personal: string | null }): string | null {
  const personal = sides.justMe ? sides.personal : null;
  if (personal !== null && (view === "records/projects" || view === recordView("project", personal))) return "nav.personal";
  return viewNameKey(view);
}

/** The way back from a record's page and the wording key that names it: the screen the page was opened from, else the list the
 * page belongs to. For a person with nothing beside Personal, Personal's own page, opened directly, goes back to Today, and an area's to Personal. */
export function wayBack(from: View | null, kind: string, id: string, sides: { justMe: boolean; personal: string | null }): { view: View; key: string } {
  const personal = sides.justMe ? sides.personal : null;
  let view: View = from ?? OWN_LIST[kind] ?? "today";
  if (personal && !from && kind === "project") view = id === personal ? "today" : recordView("project", personal);
  return { view, key: backNameKey(view, sides) ?? "nav.home" };
}
