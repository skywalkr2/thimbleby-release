import { recordView } from "./views";
import { backNameKey, wayBack } from "./view-names";

// The way back from a record's page names only what the person's menu holds (S-1669): a person with nothing beside Personal
// has no Projects in their menu, so no page of theirs offers "‹ Projects".
const PERSONAL = "PRJ-personal";
const AREA = "PRJ-area";
const JUST_ME = { justMe: true, personal: PERSONAL };
const WITH_SIDES = { justMe: false, personal: PERSONAL };

test("with nothing beside Personal, Personal's own page opened directly goes back to Today, and an area's to Personal, never to Projects", () => {
  expect(wayBack(null, "project", PERSONAL, JUST_ME)).toEqual({ view: "today", key: "nav.home" });
  expect(wayBack(null, "project", AREA, JUST_ME)).toEqual({ view: recordView("project", PERSONAL), key: "nav.personal" });
  // The list's own address shows Personal's page for this person, so a page opened from it names Personal.
  expect(wayBack("records/projects", "project", AREA, JUST_ME)).toEqual({ view: "records/projects", key: "nav.personal" });
  expect(wayBack(recordView("project", PERSONAL), "action", "ACT-1", JUST_ME)).toEqual({ view: recordView("project", PERSONAL), key: "nav.personal" });
});

test("with sides the way back is the screen the page was opened from, else its own list, as before", () => {
  expect(wayBack(null, "project", PERSONAL, WITH_SIDES)).toEqual({ view: "records/projects", key: "nav.projects" });
  expect(wayBack(null, "action", "ACT-1", WITH_SIDES)).toEqual({ view: "work/open", key: "nav.open" });
  expect(wayBack("today", "project", AREA, WITH_SIDES)).toEqual({ view: "today", key: "nav.home" });
  // A screen the person came from is kept whoever they are.
  expect(wayBack("schedule", "project", PERSONAL, JUST_ME)).toEqual({ view: "schedule", key: "nav.schedule" });
});

test("any screen's way back to where a person with only their own life came from is named as their menu names it", () => {
  expect(backNameKey("records/projects", JUST_ME)).toBe("nav.personal");
  expect(backNameKey("records/projects", WITH_SIDES)).toBe("nav.projects");
  expect(backNameKey("schedule", JUST_ME)).toBe("nav.schedule");
  expect(backNameKey(null, JUST_ME)).toBeNull();
});
