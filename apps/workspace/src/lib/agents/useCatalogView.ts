"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Route } from "next";
import { useNavigation, useSearchParams } from "@opal/navigation";
import { catalogQuery, parseCatalogView, type CatalogView } from "./catalogView";

// Browsers limit how often a page may write its address, so typing is written once it pauses.
const TYPING_PAUSE_MS = 300;

/**
 * The catalog's view, kept in the link. The text being typed is the page's own until typing pauses. A change replaces
 * the address, so Back leaves the catalog in one step and returns to it as it was.
 */
export function useCatalogView(): [CatalogView, (change: Partial<CatalogView>) => void] {
  const params = useSearchParams();
  const navigation = useNavigation();
  const inLink = useMemo(() => parseCatalogView(params), [params]);
  // As typed, which can end in a space that the link leaves out.
  const [typed, setTyped] = useState<string | null>(null);
  const latestTyped = useRef(typed);
  const written = useRef(inLink.q);
  const type = useCallback((text: string | null) => {
    latestTyped.current = text;
    setTyped(text);
  }, []);

  // The search in the link changed, and not from here: someone followed a link to the catalog.
  useEffect(() => {
    if (inLink.q === written.current) return;
    written.current = inLink.q;
    type(null);
  }, [inLink.q, type]);

  const write = useCallback(
    (change: Partial<CatalogView>) => {
      // From the address, not from what is on screen: with many agents the page can be a click behind.
      const current = parseCatalogView(new URLSearchParams(window.location.search));
      const next = { ...current, q: latestTyped.current ?? current.q, ...change };
      const query = catalogQuery(next);
      written.current = next.q.trim();
      // SAFETY: a route of the app with a query, which the route types do not describe.
      navigation.go((query ? `/app/agents?${query}` : "/app/agents") as Route, {
        replace: true,
        shallow: true,
        scroll: false,
      });
    },
    [navigation]
  );

  useEffect(() => {
    if (typed === null || typed.trim() === written.current) return;
    const timer = setTimeout(() => write({}), TYPING_PAUSE_MS);
    return () => clearTimeout(timer);
  }, [typed, write]);

  const view = useMemo(() => (typed === null ? inLink : { ...inLink, q: typed }), [typed, inLink]);
  const change = useCallback(
    ({ q, ...rest }: Partial<CatalogView>) => {
      if (q !== undefined) type(q);
      if (Object.keys(rest).length > 0) write(rest);
    },
    [type, write]
  );
  return [view, change];
}
