// How the words the assistant has learned are listed (design 7.18): A to Z, or the newest first when the person chose that. The
// choice is kept on this device.
import { useState } from "react";

export type WordOrder = "name" | "newest";

const STORE = "thimbleby.words.order";
let memory: WordOrder | null = null;

/** The order the person last chose; A to Z when none. */
export function keptOrder(): WordOrder {
  if (memory) return memory;
  try {
    return window.localStorage.getItem(STORE) === "newest" ? "newest" : "name";
  } catch {
    return "name"; // Storage is blocked: nothing was kept.
  }
}

function keepOrder(order: WordOrder): void {
  memory = order;
  try {
    window.localStorage.setItem(STORE, order);
    memory = null;
  } catch {
    // Kept for this page only.
  }
}

/** The order the words are listed in, and the change of it. */
export function useWordOrder(): [WordOrder, (order: WordOrder) => void] {
  const [order, setOrder] = useState(keptOrder);
  return [
    order,
    (next) => {
      keepOrder(next);
      setOrder(next);
    },
  ];
}

const letters = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });

/** The words in an order: `newest` as they come (the list is newest first), else A to Z whatever their capitals. */
export function ordered<T extends { term: string; text: string }>(entries: T[], order: WordOrder): T[] {
  return order === "newest" ? entries : [...entries].sort((a, b) => letters.compare(a.term || a.text, b.term || b.text));
}
