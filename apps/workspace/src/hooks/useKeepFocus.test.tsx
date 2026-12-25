import { fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import useKeepFocus from "@/hooks/useKeepFocus";

function Page({ working }: { working: boolean }) {
  const area = useRef<HTMLElement>(null);
  useKeepFocus(area);
  return (
    <section ref={area}>
      <h2 data-focus-home="" tabIndex={-1}>Draft</h2>
      {working && <p data-focus-first="" tabIndex={-1}>Checking</p>}
    </section>
  );
}

/** What the hook asks for when the focused progress line, at `top` on the screen, goes away after a scroll. */
function focusAfter(top: number) {
  const { rerender } = render(<Page working />);
  const progress = screen.getByText("Checking");
  progress.focus();
  progress.getBoundingClientRect = () => ({ top, bottom: top + 20 }) as DOMRect;
  fireEvent.scroll(document);
  const focus = jest.spyOn(screen.getByText("Draft"), "focus");
  rerender(<Page working={false} />);
  expect(screen.getByText("Draft")).toHaveFocus();
  return focus.mock.calls[0]?.[0];
}

describe("useKeepFocus", () => {
  it("does not scroll the page for someone who scrolled on to read", () => {
    expect(focusAfter(-900)).toEqual({ preventScroll: true });
  });

  it("scrolls to the next place when the old one was in view", () => {
    expect(focusAfter(100)).toEqual({ preventScroll: false });
  });
});
