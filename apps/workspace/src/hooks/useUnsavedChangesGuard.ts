"use client";

import { historyPosition, useNavigation } from "@opal/navigation";
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import type { Route } from "next";
import { guardHistory } from "@/lib/historyGuard";
import { useUnsavedChangesNavigation } from "@/providers/UnsavedChangesNavigationProvider";

interface UnsavedChangesGuardOptions {
  isDirty: boolean;
  onDiscard?: () => void;
}

/** Goes through the history again, this time without a question. */
const travel = (steps: number, leaving: RefObject<boolean>) => () => {
  leaving.current = true;
  window.history.go(steps);
};

export default function useUnsavedChangesGuard({
  isDirty,
  onDiscard,
}: UnsavedChangesGuardOptions) {
  const navigation = useNavigation();
  const { registerGuard } = useUnsavedChangesNavigation();
  const [confirmationOpen, setConfirmationOpen] = useState(false);
  const pendingNavigation = useRef<(() => void) | null>(null);
  const onDiscardRef = useRef(onDiscard);
  // What had the focus when the question came up.
  const askedFrom = useRef<Element | null>(null);
  // This page's place in the history, and whether Back or Forward has left it for a moment.
  const here = useRef<{ position: number; page: string } | null>(null);
  const away = useRef(false);
  const leaving = useRef(false);

  useEffect(() => {
    onDiscardRef.current = onDiscard;
  }, [onDiscard]);

  const requestLeave = useCallback(
    (navigate: () => void) => {
      if (!isDirty) {
        navigate();
        return;
      }
      pendingNavigation.current = navigate;
      const focused = document.activeElement;
      if (!focused?.closest("[role='dialog']")) askedFrom.current = focused;
      setConfirmationOpen(true);
    },
    [isDirty]
  );

  const cancelLeave = useCallback(() => {
    pendingNavigation.current = null;
    setConfirmationOpen(false);
    // Once the dialog has gone, back to where the person was.
    setTimeout(() => {
      const from = askedFrom.current;
      if (document.activeElement === document.body && from instanceof HTMLElement) from.focus();
    }, 50);
  }, []);

  const discardAndLeave = useCallback(() => {
    const navigate = pendingNavigation.current;
    pendingNavigation.current = null;
    setConfirmationOpen(false);
    onDiscardRef.current?.();
    navigate?.();
  }, []);

  useEffect(() => {
    if (!isDirty) return;
    return registerGuard(requestLeave);
  }, [isDirty, registerGuard, requestLeave]);

  useEffect(() => {
    if (isDirty) return;
    pendingNavigation.current = null;
    setConfirmationOpen(false);
  }, [isDirty]);

  // After every render: the address can change without leaving the page.
  useEffect(() => {
    if (!away.current) here.current = { position: historyPosition(), page: window.location.pathname + window.location.search };
  });

  useEffect(() => {
    if (!isDirty) return;

    // Back and Forward have already changed the address when they can be noticed. So this goes back to the page's own
    // entry, before the router hears of it, and asks.
    return guardHistory((event) => {
      const home = here.current;
      if (leaving.current || !home) {
        leaving.current = false;
        return;
      }
      const isHome = window.location.pathname + window.location.search === home.page;
      if (isHome && !away.current) return; // a move within the page
      event.stopImmediatePropagation();
      if (isHome) {
        away.current = false;
        return;
      }
      // Without the Navigation API an entry can have lost its place; then Back is by far the likelier.
      const steps = historyPosition() - home.position || -1;
      away.current = true;
      window.history.go(-steps);
      requestLeave(travel(steps, leaving));
    });
  }, [isDirty, requestLeave]);

  useEffect(() => {
    if (!isDirty) return;

    function warnBeforeUnload(event: BeforeUnloadEvent) {
      event.preventDefault();
    }

    function guardInternalLink(event: MouseEvent) {
      if (
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey
      ) {
        return;
      }
      const target = event.target;
      if (!(target instanceof Element)) return;
      const anchor = target.closest<HTMLAnchorElement>("a[href]");
      if (!anchor || anchor.target || anchor.hasAttribute("download")) return;

      const destination = new URL(anchor.href, window.location.href);
      const current = new URL(window.location.href);
      if (
        destination.origin !== current.origin ||
        (destination.pathname === current.pathname &&
          destination.search === current.search)
      ) {
        return;
      }

      event.preventDefault();
      requestLeave(() =>
        navigation.go(
          `${destination.pathname}${destination.search}${destination.hash}` as Route
        )
      );
    }

    window.addEventListener("beforeunload", warnBeforeUnload);
    document.addEventListener("click", guardInternalLink, true);
    return () => {
      window.removeEventListener("beforeunload", warnBeforeUnload);
      document.removeEventListener("click", guardInternalLink, true);
    };
  }, [isDirty, requestLeave, navigation]);

  return {
    confirmationOpen,
    requestLeave,
    cancelLeave,
    discardAndLeave,
  };
}
