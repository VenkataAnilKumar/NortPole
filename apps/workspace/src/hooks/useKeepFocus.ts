"use client";

import { useEffect, useRef, type RefObject } from "react";

const isUsable = (element: HTMLElement) => element.isConnected && !element.matches(":disabled, [aria-disabled='true']");
const inDialog = (element: EventTarget | null) =>
  element instanceof Element && element.closest("[role='dialog'], [role='alertdialog']") !== null;

const isInView = (element: HTMLElement) => {
  const { top, bottom } = element.getBoundingClientRect();
  return bottom > 0 && top < window.innerHeight;
};

/**
 * Keeps the keyboard's place in a part of the page. A button that goes away or is disabled by its own action drops the
 * focus to the top of the page. This gives it back to that button when it can be used again, or else to the next best
 * place in `root`:
 *
 * 1. `data-focus-first`: what the person should notice, such as the progress of what they started;
 * 2. the nearest `data-focus-place` that was around the button and is still there, or is there again;
 * 3. `data-focus-home`.
 *
 * These need a `tabIndex` of -1 unless they are controls. Someone who moved the focus elsewhere is left alone, and the
 * page does not scroll for someone who scrolled the old place out of view to read something else.
 */
export default function useKeepFocus<T extends HTMLElement>(root: RefObject<T | null>, busy = false) {
  const last = useRef<{ element: HTMLElement; places: string[]; scrolledAway: boolean } | null>(null);

  useEffect(() => {
    const area = root.current;
    if (!area) return;
    const enter = ({ target }: FocusEvent) => {
      if (!(target instanceof HTMLElement)) return;
      const places: string[] = [];
      for (let at: Element | null = target; at && at !== area; at = at.parentElement) {
        if (at instanceof HTMLElement && at.dataset.focusPlace) places.push(at.dataset.focusPlace);
      }
      last.current = { element: target, places, scrolledAway: false };
    };
    const leave = ({ target, relatedTarget }: FocusEvent) => {
      if (relatedTarget instanceof Node && area.contains(relatedTarget)) return;
      // A question about the action: the focus comes back when it is answered.
      if (inDialog(relatedTarget)) return;
      // Some browsers also say this while the element is being removed, so look once that is done.
      queueMicrotask(() => {
        if (last.current?.element === target && isUsable(last.current.element)) last.current = null;
      });
    };
    // Noted while scrolling, because an element that is gone has no place on the screen.
    const scrolled = () => {
      if (last.current?.element.isConnected) last.current.scrolledAway = !isInView(last.current.element);
    };
    area.addEventListener("focusin", enter);
    document.addEventListener("scroll", scrolled, { capture: true, passive: true });
    area.addEventListener("focusout", leave);
    return () => {
      area.removeEventListener("focusin", enter);
      area.removeEventListener("focusout", leave);
      document.removeEventListener("scroll", scrolled, { capture: true });
    };
  }, [root]);

  // After every render: any of them can take the focused element away.
  useEffect(() => {
    const area = root.current;
    const from = last.current;
    if (!area || !from || busy) return;
    const active = document.activeElement;
    if (active && active !== document.body && (active !== from.element || isUsable(from.element))) return;
    const places = from.places.map((name) => area.querySelector<HTMLElement>(`[data-focus-place="${CSS.escape(name)}"]`));
    const next = isUsable(from.element)
      ? from.element
      : [area.querySelector<HTMLElement>("[data-focus-first]"), ...places, area.querySelector<HTMLElement>("[data-focus-home]")].find(
          (element) => element && isUsable(element)
        );
    last.current = null;
    next?.focus({ preventScroll: from.scrolledAway });
  });
}
