import { answeredWrites, api } from "./api";

afterEach(() => void vi.unstubAllGlobals());

const answers = (make: () => Response) => vi.stubGlobal("fetch", vi.fn(async () => make()));

// The server answers these three with 204 and no body (`api/desktop_routes.py`, S-2880).
test.each([
  ["Show the log files", api.logFilesOpen],
  ["Open the workspace folder", api.removalOpenFolder],
  ["Show the app", api.removalShowApp],
] as const)("%s went well when the server answers with nothing", async (_, press) => {
  answers(() => new Response(null, { status: 204 }));
  const before = answeredWrites.seq;
  await expect(press()).resolves.toBeUndefined();
  expect(answeredWrites.seq).toBe(before + 1);
});

test("a refusal of one is still a refusal, in the server's words", async () => {
  answers(() => Response.json({ detail: "The folder isn't there yet." }, { status: 409 }));
  await expect(api.logFilesOpen()).rejects.toMatchObject({ status: 409, detail: "The folder isn't there yet." });
});

test.each(["", "{\"available\": tr"])("an answer that should hold something and is broken still fails (%j)", async (body) => {
  answers(() => new Response(body, { status: 200, headers: { "content-type": "application/json" } }));
  await expect(api.logFiles()).rejects.toThrow();
});
