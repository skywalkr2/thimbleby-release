// Which version of the server's live stream a read began at. The server puts it on every read's answer; the live stream's hello
// carries the version it connected at, so a read that began no earlier than that is already up to date and is not read again.
const versions = new WeakMap<object, number>();

/** Notes the version a read's answer says it began at (the answer's header), on the data the read returned. */
export function tagRead<T>(data: T, header: string | null): T {
  const version = header === null ? Number.NaN : Number(header);
  if (data !== null && typeof data === "object" && Number.isFinite(version)) versions.set(data, version);
  return data;
}

/** The version the data was read at, or null when it names none (an older server, or data that is not an object). */
export function readVersionOf(data: unknown): number | null {
  return data !== null && typeof data === "object" ? (versions.get(data) ?? null) : null;
}

/** Data made from a read's answer, with the version that answer was read at: without it the hello would read it again. */
export function readWith<T extends object>(made: T, answer: unknown): T {
  const version = readVersionOf(answer);
  if (version !== null) versions.set(made, version);
  return made;
}
