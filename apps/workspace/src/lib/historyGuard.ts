type HistoryGuard = (event: PopStateEvent) => void;

const guards: HistoryGuard[] = [];

// `popstate` listeners on the window run in the order they were added, whether they capture or not. The router adds its
// own when the app starts, so this one has to be there first: `instrumentation-client.ts` loads it before that.
if (typeof window !== "undefined") {
  window.addEventListener("popstate", (event) => guards.at(-1)?.(event));
}

/** Lets a page hear of Back and Forward before the router does, and stop them. Returns how to end that. */
export function guardHistory(guard: HistoryGuard): () => void {
  guards.push(guard);
  return () => {
    guards.splice(guards.indexOf(guard), 1);
  };
}
