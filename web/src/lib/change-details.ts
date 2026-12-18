import { useQuery } from "@tanstack/react-query";
import { api, type S } from "./api";

/** One change, whole, by its request: what a line or detail that shows a single change reads, in place of the list of every change.
 * Read again after a change of it (the list's own key, `changes`, starts it). Nothing is asked for while `request` is empty or `wanted` is false. */
export function useOneChange(request: string | null | undefined, wanted = true) {
  return useQuery({ queryKey: ["changes", "one", request ?? ""], queryFn: () => api.change(request ?? ""), enabled: wanted && !!request });
}

/** The change that holds a question, whole: for a line that names only its question. */
export function useChangeAsking(question: string | null | undefined) {
  return useQuery({ queryKey: ["changes", "asking", question ?? ""], queryFn: () => api.changeAsking(question ?? ""), enabled: !!question });
}

/** A change as the person reads it opened. The list gives each change its row (its items by title and state, no more); the
 * details, each item in full with its groups and what the run was told, are read when the change is opened, and again after
 * a change of it (the list's own key, `changes`, starts theirs). A change that comes whole (a test's, or one read already) is
 * given as it is, `pending` is true only while the details of a listed one are on their way, and `failed` when they could not be read. */
export function useChangeDetails(item: S["ChangeItem"] | undefined, wanted = true): { item: S["ChangeItem"] | undefined; pending: boolean; failed: boolean } {
  const partial = !!item?.changeset?.partial;
  const details = useQuery({
    queryKey: ["changes", "one", item?.id, item?.version],
    queryFn: () => api.change(item?.id ?? ""),
    enabled: partial && wanted,
  });
  if (!item || !partial) return { item, pending: false, failed: false };
  if (details.data?.changeset) return { item: { ...item, changeset: details.data.changeset }, pending: false, failed: false };
  return { item, pending: wanted && !details.isError, failed: wanted && details.isError };
}
