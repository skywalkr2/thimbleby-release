import cities from "./time-zone-cities.json";
import { zoneChoices, zoneCity, zoneLabel, zoneOffset, zoneSearch } from "./time-zones";

test("a zone is its city and its general name, never its id", () => {
  expect(zoneCity("America/Argentina/Buenos_Aires")).toBe("Buenos Aires");
  expect(zoneLabel("America/New_York")).toBe("New York (Eastern time)");
  expect(zoneLabel("America/Chicago")).toBe("Chicago (Central time)");
  expect(zoneLabel("Europe/Paris")).not.toMatch(/\//);
});

test("a zone's name is the one it goes by now, not the one it had in the past (S-1967)", () => {
  expect(zoneLabel("Europe/Kyiv")).toBe("Kyiv (Eastern European time)");
  expect(zoneLabel("America/Anchorage")).toBe("Anchorage (Alaska time)");
  expect(zoneLabel("Africa/Algiers")).toBe("Algiers (Central European time)");
});

test("the names a zone is also found by belong to one zone that exists, and none is a city the list has (S-1966)", () => {
  const words = Object.values(cities).flat();
  expect(words.filter((w, i) => words.indexOf(w) !== i)).toEqual([]);
  // Another zone's own city is never taken over (an old name of the same zone is no other zone).
  const place = (id: string) => new Intl.DateTimeFormat("en-US", { timeZone: id }).resolvedOptions().timeZone;
  const taken = Object.entries(cities).flatMap(([id, names]) => Intl.supportedValuesOf("timeZone").filter((z) => names.includes(zoneCity(z)) && place(z) !== place(id)));
  expect(taken).toEqual([]);
  expect(zoneSearch("Asia/Kolkata")).toContain("Mumbai");
  expect(zoneSearch("Europe/Paris")).not.toContain("Paris");
  expect(zoneSearch("UTC")).toBeUndefined();
});

test("a zone with no city is shown as it is", () => {
  expect(zoneLabel("UTC")).toBe("UTC");
});

test("the choices are in the order of their labels, each zone once", () => {
  const found = zoneChoices(["Europe/Paris", "America/New_York", "Europe/Paris", "America/Chicago"]);
  expect(found.map((c) => c.id)).toEqual(["America/Chicago", "Europe/Paris", "America/New_York"].sort((a, b) => zoneLabel(a).localeCompare(zoneLabel(b), "en")));
  expect(new Set(found.map((c) => c.id)).size).toBe(found.length);
});

test("an offset is spaced, with a true minus sign, so it never reads as a code", () => {
  expect(zoneOffset("Asia/Kolkata")).toBe("UTC +5:30");
  expect(zoneOffset("Pacific/Honolulu")).toBe("UTC −10");
});
