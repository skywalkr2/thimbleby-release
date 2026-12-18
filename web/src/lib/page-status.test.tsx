import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { OPENING_NOTICE_MS, REFRESH_NOTICE_MS, usePageStatus } from "./page-status";

const wrapper = (client: QueryClient) =>
  function Wrapper(props: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{props.children}</QueryClientProvider>;
  };

/** A read on screen that the test answers by hand. */
function heldRead(client: QueryClient, key: string) {
  const answers: ((value: string) => void)[] = [];
  const observer = new QueryObserver(client, {
    queryKey: [key],
    queryFn: () => new Promise<string>((resolve) => answers.push(resolve)),
  });
  const stop = observer.subscribe(() => undefined);
  return { answers, stop };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

test("an opening that takes under half a second says nothing", async () => {
  const client = new QueryClient();
  const { answers, stop } = heldRead(client, "today/queue");
  const { result } = renderHook(() => usePageStatus("today"), { wrapper: wrapper(client) });
  await act(async () => {
    vi.advanceTimersByTime(OPENING_NOTICE_MS - 50);
  });
  expect(result.current.phase).toBeNull();
  await act(async () => answers[0]("done"));
  await act(async () => {
    vi.advanceTimersByTime(OPENING_NOTICE_MS * 4);
  });
  expect(result.current.phase).toBeNull();
  stop();
});

test("a longer opening says so after half a second, on Today and on any other screen, and ends with the reads", async () => {
  const client = new QueryClient();
  const { answers, stop } = heldRead(client, "projects");
  const { result } = renderHook(() => usePageStatus("projects"), { wrapper: wrapper(client) });
  await act(async () => {
    vi.advanceTimersByTime(OPENING_NOTICE_MS + 10);
  });
  expect(result.current).toEqual({ phase: "opening", today: false });
  await act(async () => answers[0]("done"));
  expect(result.current.phase).toBeNull();
  stop();
  const today = renderHook(() => usePageStatus("today"), { wrapper: wrapper(client) });
  expect(today.result.current.today).toBe(true);
});

test("the shell's own reads, such as the status read, are never the screen's opening", async () => {
  const client = new QueryClient();
  const { stop } = heldRead(client, "status");
  const { result } = renderHook(() => usePageStatus("today"), { wrapper: wrapper(client) });
  await act(async () => {
    vi.advanceTimersByTime(OPENING_NOTICE_MS * 10);
  });
  expect(result.current.phase).toBeNull();
  stop();
});

test("a refresh of the screen's own reads says so only after 3 seconds, and stops when they answer", async () => {
  const client = new QueryClient();
  client.setQueryData(["projects"], "old");
  const { answers, stop } = heldRead(client, "projects");
  const { result } = renderHook(() => usePageStatus("projects"), { wrapper: wrapper(client) });
  // The cached read is already on screen: refetching it is a refresh, not an opening.
  await act(async () => {
    vi.advanceTimersByTime(REFRESH_NOTICE_MS - 100);
  });
  expect(result.current.phase).toBeNull();
  await act(async () => {
    vi.advanceTimersByTime(200);
  });
  expect(result.current.phase).toBe("refreshing");
  await act(async () => answers[0]("new"));
  expect(result.current.phase).toBeNull();
  stop();
});

test("a quick refresh says nothing", async () => {
  const client = new QueryClient();
  client.setQueryData(["projects"], "old");
  const { answers, stop } = heldRead(client, "projects");
  const { result } = renderHook(() => usePageStatus("projects"), { wrapper: wrapper(client) });
  await act(async () => {
    vi.advanceTimersByTime(1000);
  });
  await act(async () => answers[0]("new"));
  await act(async () => {
    vi.advanceTimersByTime(REFRESH_NOTICE_MS * 2);
  });
  expect(result.current.phase).toBeNull();
  stop();
});

test("reads a screen starts after its opening are not an opening again", async () => {
  const client = new QueryClient();
  const first = heldRead(client, "projects");
  const { result } = renderHook(() => usePageStatus("projects"), { wrapper: wrapper(client) });
  await act(async () => first.answers[0]("done"));
  const later = heldRead(client, "people");
  await act(async () => {
    vi.advanceTimersByTime(OPENING_NOTICE_MS * 4);
  });
  expect(result.current.phase).toBeNull();
  first.stop();
  later.stop();
});
