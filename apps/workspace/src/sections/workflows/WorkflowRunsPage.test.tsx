import { SWRConfig } from "swr";
import { act, render, screen } from "@tests/setup/test-utils";
import WorkflowRunsPage from "@/sections/workflows/WorkflowRunsPage";

const RUN = {
  id: "aaaaaaaa-0000-0000-0000-000000000000",
  schedule_id: "s",
  name: "Weekly brief",
  created_at: "2026-12-01T10:00:00Z",
  trigger: "manual",
  outcome: "ran",
  reason: null,
  task_id: "t1",
  chat_session_id: null,
  chat_message_id: null,
  file_name: null,
  expense_review: false,
  retry_of_id: null,
  retry_id: null,
  can_retry: false,
  drive_source: null,
};

/** How often the page asks for the runs in the ten seconds after it showed them. */
async function asksAgain(task_state: string) {
  jest.useFakeTimers();
  try {
    const fetched = jest.fn(async () => ({ ok: true, status: 200, json: async () => ({ runs: [{ ...RUN, task_state }], next_before: null }) }));
    global.fetch = fetched as unknown as typeof fetch;
    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <WorkflowRunsPage />
      </SWRConfig>
    );
    expect(await screen.findByText("Weekly brief")).toBeInTheDocument();
    const before = fetched.mock.calls.length;
    await act(async () => jest.advanceTimersByTimeAsync(10_000));
    return fetched.mock.calls.length - before;
  } finally {
    jest.useRealTimers();
  }
}

describe("WorkflowRunsPage", () => {
  it.each(["planning", "running", "reworking"])("follows a run whose draft is %s", async (state) => {
    expect(await asksAgain(state)).toBeGreaterThan(0);
  });

  it("rests when nothing is at work", async () => {
    expect(await asksAgain("draft_ready")).toBe(0);
  });
});
