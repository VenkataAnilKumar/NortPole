import { SWRConfig } from "swr";
import { act, render, screen, setupUser, waitFor, within } from "@tests/setup/test-utils";
import ReviewedTasksPage from "@/sections/reviewedTasks/ReviewedTasksPage";

// The address, followed the way Next follows it.
jest.mock("next/navigation", () => {
  const { useSyncExternalStore } = jest.requireActual<typeof import("react")>("react");
  const { nextNavigationMock } = jest.requireActual<typeof import("@tests/setup/mocks/nextNavigation")>("@tests/setup/mocks/nextNavigation");
  const listeners = new Set<() => void>();
  const replaceState = window.history.replaceState.bind(window.history);
  window.history.replaceState = (...args) => {
    replaceState(...args);
    listeners.forEach((listener) => listener());
  };
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  };
  return {
    ...nextNavigationMock,
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
  };
});

const claim = (i: number, text: string, more = {}) => ({ i, text, cites: [], status: "unsupported", decision: null, ...more });
const TASK = {
  id: "t1",
  title: "Rent summary",
  request: "Sum up the lease",
  desired_output: "",
  state: "draft_ready",
  version: 5,
  plan: ["Find the lease"],
  plan_route: "local",
  plan_error: null,
  revision_note: null,
  updated_at: "2026-12-01T10:00:00Z",
  draft_text: "The rent is 900. It rises.",
  draft_sources: [],
  draft_route: "local",
  run_error: null,
  run_step: null,
  draft_hash: "h5",
  draft_version: 1,
  draft_versions: [],
  can_repair: true,
  withheld: false,
  withheld_message: null,
  draft_claims: [claim(0, "The rent is 900."), claim(1, "It rises.", { decision: "keep" })],
  draft_check: null,
  approved_at: null,
  exported_at: null,
};
type FakeTask = Omit<typeof TASK, "draft_text" | "run_step"> & { draft_text: string | null; run_step: string | null };

let tasks: FakeTask[];
let sent: { url: string; method: string; body: Record<string, unknown> }[];
/** The answer to the next change: a task, or a refusal. */
let answer: (url: string) => FakeTask | string;
let down: boolean;
let refresh: () => void;

function open(...given: Partial<FakeTask>[]) {
  tasks = given.map((t, i) => ({ ...TASK, id: `t${i + 1}`, ...t }));
  window.history.replaceState(null, "", "/app/workflows/drafts?task=t1");
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false, focusThrottleInterval: 0 }}>
      <ReviewedTasksPage />
    </SWRConfig>
  );
  return setupUser();
}

/** Another tab changed the first task, and this page looks again. */
async function changedElsewhere(change: Partial<FakeTask>) {
  tasks = [{ ...tasks[0]!, version: tasks[0]!.version + 1, ...change }, ...tasks.slice(1)];
  await act(async () => refresh());
}

beforeEach(() => {
  sent = [];
  down = false;
  answer = () => tasks[0]!;
  refresh = () => window.dispatchEvent(new Event("focus"));
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const reply = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body });
    if (down) return reply(502, {});
    if (init?.method && init.method !== "GET") {
      sent.push({ url, method: init.method, body: JSON.parse(String(init.body)) });
      const result = answer(url);
      return typeof result === "string" ? reply(409, { detail: result }) : reply(200, result);
    }
    if (url === "/api/tasks") return reply(200, tasks);
    const one = tasks.find((t) => url === `/api/tasks/${t.id}`);
    return one ? reply(200, one) : reply(404, {});
  }) as unknown as typeof fetch;
});

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const editor = () => screen.getByRole("textbox", { name: /Edit the draft/ });

describe("ReviewedTasksPage", () => {
  it("offers no approval while the draft is being edited", async () => {
    const user = open({ draft_claims: [] });
    await user.click(await screen.findByRole("button", { name: "Edit draft" }));
    expect(editor()).toHaveFocus();
    expect(screen.queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel draft" })).not.toBeInTheDocument();
    await user.click(button("Cancel"));
    expect(button(/Approve/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /^Draft/ })).toHaveFocus();
  });

  it("keeps what was typed when the draft changes elsewhere, and says so", async () => {
    const user = open({});
    await user.click(await screen.findByRole("button", { name: "Edit draft" }));
    await user.type(editor(), " My words.");
    await changedElsewhere({ draft_text: "Another text.", draft_version: 2 });
    expect(await screen.findByTestId("changed-notice")).toHaveTextContent("your text replaces it");
    expect(editor()).toHaveValue("The rent is 900. It rises. My words.");

    await changedElsewhere({ state: "reworking" });
    expect(await screen.findByText(/Your text stays here/)).toBeInTheDocument();
    expect(button("Save as a new version")).toBeDisabled();
    expect(editor()).toHaveValue("The rent is 900. It rises. My words.");
  });

  it("shows why a change was refused, with the draft as it is now", async () => {
    const user = open({});
    answer = () => {
      tasks = [{ ...tasks[0]!, version: 6, draft_text: "New.", draft_claims: [claim(0, "A new sentence.")] }];
      return "This draft changed in the meantime, so nothing was saved.";
    };
    await user.click(await screen.findByRole("button", { name: "Remove" }));
    expect(await screen.findByText(/A new sentence/)).toBeInTheDocument();
    expect(screen.getByText(/nothing was saved/)).toBeInTheDocument();
  });

  it("asks before it cancels a draft for good", async () => {
    const user = open({});
    await user.click(await screen.findByRole("button", { name: "Cancel draft" }));
    const dialog = await screen.findByRole("dialog");
    expect(sent).toEqual([]);
    answer = () => (tasks = [{ ...tasks[0]!, state: "cancelled", version: 6 }])[0]!;
    await user.click(within(dialog).getByRole("button", { name: "Cancel draft" }));
    await waitFor(() => expect(sent).toEqual([{ url: "/api/tasks/t1/cancel", method: "POST", body: { version: 5 } }]));
  });

  it("takes a decision back", async () => {
    const user = open({});
    await user.click(await screen.findByRole("button", { name: "Decide again" }));
    expect(sent[0]).toEqual({ url: "/api/tasks/t1/claims/1", method: "POST", body: { version: 5, decision: null } });
  });

  it("keeps the chosen sentences and the note when sending them back is refused", async () => {
    const user = open({});
    await user.click(await screen.findByRole("button", { name: "Rewrite sentences" }));
    const note = screen.getByRole("textbox", { name: /What should change/ });
    await user.type(note, "Shorter");
    answer = () => "No model is available.";
    await user.click(button("Send 1 sentence back"));
    expect(await screen.findByText("No model is available.")).toBeInTheDocument();
    expect(note).toHaveValue("Shorter");
    expect(button("Send 1 sentence back")).toBeInTheDocument();

    await changedElsewhere({ draft_version: 2 });
    expect(await screen.findByText(/choose the sentences again/)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /What should change/ })).toHaveValue("Shorter");
  });

  it("moves the keyboard to the next step when a button goes away", async () => {
    const user = open({ state: "plan_review", draft_text: null });
    answer = () => (tasks = [{ ...tasks[0]!, state: "running", run_step: "searching", version: 6 }])[0]!;
    (await screen.findByRole("button", { name: /Accept/ })).focus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.getByTestId("run-progress")).toHaveFocus());
  });

  it("does not take the keyboard from someone who moved on", async () => {
    open({}, { title: "Second" });
    (await screen.findByRole("button", { name: "Edit draft" })).focus();
    button("New draft").focus();
    await changedElsewhere({ state: "approved" });
    expect(button("New draft")).toHaveFocus();
  });

  it("goes to the draft that was picked, and keeps it in the address", async () => {
    const user = open({}, { title: "Second" });
    await user.click(await screen.findByRole("button", { name: /Second/ }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Second" })).toHaveFocus());
    expect(window.location.search).toBe("?task=t2");
    await user.click(button("Back to your drafts"));
    expect(button(/^Second/)).toHaveFocus();
  });

  it("asks before another draft takes the place of typed text", async () => {
    const user = open({}, { title: "Second" });
    await user.click(await screen.findByRole("button", { name: "Edit draft" }));
    await user.type(editor(), "x");
    await user.click(button(/^Second/));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(window.location.search).toBe("?task=t1");
  });

  it("keeps the list, and does not claim that work goes on, when the server can't be reached", async () => {
    open({ state: "running", draft_text: null, run_step: "searching" });
    expect(await screen.findByText(/the run continues/)).toBeInTheDocument();
    down = true;
    await act(async () => refresh());
    expect(await screen.findByText(/can't be reached/)).toBeInTheDocument();
    expect(screen.queryByText(/the run continues/)).not.toBeInTheDocument();
    expect(screen.getByText(/list could not be updated/)).toBeInTheDocument();
    expect(button(/^Rent summary/)).toBeInTheDocument();
  });

  it("says that sentences are being rewritten, not checked", async () => {
    open({ state: "reworking", run_step: "repairing" });
    expect(await screen.findByRole("button", { name: "Stop rewriting" })).toBeInTheDocument();
    expect(screen.queryByText(/when the check ends/)).not.toBeInTheDocument();
  });
});
