import { act, cleanup, renderHook } from "@testing-library/react";
import useUnsavedChangesGuard from "@/hooks/useUnsavedChangesGuard";
import {
  UnsavedChangesNavigationProvider,
  useUnsavedChangesNavigation,
} from "@/providers/UnsavedChangesNavigationProvider";

const mockReplace = jest.fn();

jest.mock("next/navigation", () => ({
  ...jest.requireActual<typeof import("@tests/setup/mocks/nextNavigation")>(
    "@tests/setup/mocks/nextNavigation"
  ).nextNavigationMock,
  useRouter: () => ({ replace: mockReplace }),
}));

describe("useUnsavedChangesGuard", () => {
  afterEach(() => {
    cleanup();
    jest.restoreAllMocks();
    mockReplace.mockReset();
    document.body.replaceChildren();
  });

  it("warns before unloading only while dirty", () => {
    const { rerender } = renderHook(
      ({ isDirty }) => useUnsavedChangesGuard({ isDirty }),
      { initialProps: { isDirty: true } }
    );

    const dirtyEvent = new Event("beforeunload", { cancelable: true });
    act(() => window.dispatchEvent(dirtyEvent));
    expect(dirtyEvent.defaultPrevented).toBe(true);

    rerender({ isDirty: false });
    const cleanEvent = new Event("beforeunload", { cancelable: true });
    act(() => window.dispatchEvent(cleanEvent));
    expect(cleanEvent.defaultPrevented).toBe(false);
  });

  it("defers requested navigation until discard is confirmed", () => {
    const navigate = jest.fn();
    const onDiscard = jest.fn();
    const { result } = renderHook(() =>
      useUnsavedChangesGuard({ isDirty: true, onDiscard })
    );

    act(() => result.current.requestLeave(navigate));
    expect(result.current.confirmationOpen).toBe(true);
    expect(navigate).not.toHaveBeenCalled();

    act(() => result.current.discardAndLeave());
    expect(onDiscard).toHaveBeenCalledTimes(1);
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(result.current.confirmationOpen).toBe(false);
  });

  it("guards navigation requested by another component", () => {
    const navigate = jest.fn();
    const { result } = renderHook(
      () => ({
        guard: useUnsavedChangesGuard({ isDirty: true }),
        navigation: useUnsavedChangesNavigation(),
      }),
      { wrapper: UnsavedChangesNavigationProvider }
    );

    act(() => result.current.navigation.requestNavigation(navigate));
    expect(result.current.guard.confirmationOpen).toBe(true);
    expect(navigate).not.toHaveBeenCalled();

    act(() => result.current.guard.discardAndLeave());
    expect(navigate).toHaveBeenCalledTimes(1);
  });

  it("cancels pending navigation without discarding changes", () => {
    const navigate = jest.fn();
    const onDiscard = jest.fn();
    const { result } = renderHook(() =>
      useUnsavedChangesGuard({ isDirty: true, onDiscard })
    );

    act(() => result.current.requestLeave(navigate));
    act(() => result.current.cancelLeave());
    expect(result.current.confirmationOpen).toBe(false);
    expect(onDiscard).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("guards unmodified internal link clicks", () => {
    const { result } = renderHook(() =>
      useUnsavedChangesGuard({ isDirty: true })
    );
    const link = document.createElement("a");
    link.href = "/target?tab=one#section";
    document.body.append(link);

    const event = new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      button: 0,
    });
    act(() => link.dispatchEvent(event));

    expect(event.defaultPrevented).toBe(true);
    expect(result.current.confirmationOpen).toBe(true);
    expect(mockReplace).not.toHaveBeenCalled();

    act(() => result.current.discardAndLeave());
    expect(mockReplace).toHaveBeenCalledWith("/target?tab=one#section");
  });

  describe("with the browser's Back and Forward", () => {
    const router = jest.fn();
    const settled = () => act(async () => new Promise((resolve) => setTimeout(resolve, 60)));
    const at = () => window.location.pathname;

    // The router starts to listen after the guard's module has loaded, and before any page is there.
    beforeEach(() => window.addEventListener("popstate", router));
    afterEach(() => {
      window.removeEventListener("popstate", router);
      router.mockReset();
      Reflect.deleteProperty(window, "navigation");
    });

    async function openPage() {
      window.history.pushState({ at: 0 }, "", "/before");
      window.history.pushState({ at: 1 }, "", "/page");
      window.history.pushState({ at: 2 }, "", "/after");
      window.history.back();
      await settled();
      router.mockReset();
      return renderHook(({ isDirty }) => useUnsavedChangesGuard({ isDirty }), { initialProps: { isDirty: true } });
    }

    it("stays on the page and asks, then goes back when told to", async () => {
      const { result } = await openPage();
      window.history.back();
      await settled();
      expect(at()).toBe("/page");
      expect(result.current.confirmationOpen).toBe(true);
      expect(router).not.toHaveBeenCalled();

      act(() => result.current.cancelLeave());
      await settled();
      expect(at()).toBe("/page");

      window.history.back();
      await settled();
      expect(result.current.confirmationOpen).toBe(true);
      act(() => result.current.discardAndLeave());
      await settled();
      expect(at()).toBe("/before");
      expect(router).toHaveBeenCalledTimes(1);
    });

    it("goes forward when Forward was pressed", async () => {
      Object.defineProperty(window, "navigation", {
        configurable: true,
        value: { get currentEntry() { return { index: window.history.state?.at ?? 0 }; } },
      });
      const { result } = await openPage();
      window.history.forward();
      await settled();
      expect(at()).toBe("/page");
      act(() => result.current.discardAndLeave());
      await settled();
      expect(at()).toBe("/after");
    });

    it("leaves Back alone when nothing is unsaved, or within the page", async () => {
      const { result, rerender } = await openPage();
      window.history.pushState({ at: 2 }, "", "/page#part");
      window.history.back();
      await settled();
      expect(result.current.confirmationOpen).toBe(false);
      expect(router).toHaveBeenCalledTimes(1);

      rerender({ isDirty: false });
      window.history.back();
      await settled();
      expect(at()).toBe("/before");
      expect(router).toHaveBeenCalledTimes(2);
    });
  });

  it("gives the focus back when the person stays", async () => {
    const { result } = renderHook(() => useUnsavedChangesGuard({ isDirty: true }));
    const button = document.createElement("button");
    document.body.append(button);
    button.focus();
    act(() => result.current.requestLeave(jest.fn()));
    button.blur(); // as the dialog does
    act(() => result.current.cancelLeave());
    await act(async () => new Promise((resolve) => setTimeout(resolve, 60)));
    expect(button).toHaveFocus();
  });
});
