// What makes two entries of a day "the same thing said more than once", written once: the Month, the week's all-day band and the phone's
// list fold identical all-day entries into one with a count on this key. To-dos that differ in where they stand or whose they are, and two
// saved days, each read from an input of its own, are never one.
export const entryFoldKey = (e: { kind: string; title: string; own: boolean; cancelled: boolean; snapshot: string; state?: string; whose?: Array<{ name: string }> }): string =>
  [e.kind, e.title, e.own, e.cancelled, e.kind === "due" ? e.state : "", (e.whose ?? []).map((o) => o.name).join(","), e.kind === "fact" ? e.snapshot : ""].join("|");
