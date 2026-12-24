import { SWRConfig } from "swr";
import { render, screen, setupUser, waitFor } from "@tests/setup/test-utils";
import AgentPage from "@/views/AgentPage/page";
import type { AgentAbout } from "@/lib/agents/types";

const openAgent = jest.fn();
jest.mock("@/lib/navigation/hooks", () => ({ useAppPosition: () => ({ openAgent }) }));

const AGENT = {
  id: 7,
  name: "Contract helper",
  description: "Answers questions about contracts",
  owner: { id: "u", email: "owner@example.com" },
  permissions: ["view"],
  tools: [],
  document_sets: [],
};
const ABOUT: AgentAbout = {
  audience: "shared",
  needs_publishing: false,
  current_version: 2,
  tested_at: "2026-11-01T12:00:00Z",
  reads: {
    scope: "chosen",
    libraries: [{ id: 1, name: "Contracts" }],
    hidden_libraries: 2,
    folders: 0,
    documents: 1,
    files: 0,
  },
  tools: [{ name: "Ticket lookup", kind: "outside", allowed: false }],
  model: {
    data_class: "confidential",
    allowed_kinds: ["local", "private"],
    redacted_kinds: ["cloud"],
    name: null,
    kind: "cloud",
    allowed: false,
    data_classes: ["public"],
  },
  pack: null,
  versions: [
    { version: 2, published_at: "2026-11-02T12:00:00Z", status: "current", change_note: "Shorter answers" },
    { version: 1, published_at: "2026-10-02T12:00:00Z", status: "withdrawn", change_note: null },
  ],
  usage: { days: 30, people: null, chats: null },
};

function open(about: Partial<AgentAbout> = {}, status = 200, id: number | null = 7) {
  global.fetch = jest.fn(async (url: RequestInfo | URL) => ({
    ok: status === 200,
    status,
    json: async () => (String(url).endsWith("/about") ? { ...ABOUT, ...about } : AGENT),
  })) as unknown as typeof fetch;
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <AgentPage agentId={id} />
    </SWRConfig>
  );
  return setupUser();
}

const items = () => screen.getAllByRole("listitem").map((item) => item.textContent);

describe("AgentPage", () => {
  it("says what the agent is for, its version and its use without small numbers", async () => {
    const user = open();
    expect(await screen.findByText("Version 2, published Nov 2, 2026")).toBeInTheDocument();
    expect(screen.getByText("Answers questions about contracts")).toBeInTheDocument();
    expect(screen.getByText("owner@example.com")).toBeInTheDocument();
    expect(screen.getByText("Fewer than 5 people")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Edit" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Start Chat" }));
    expect(openAgent).toHaveBeenCalledWith(7);
  });

  it("shows totals with the period they cover", async () => {
    open({ usage: { days: 7, people: 5, chats: 1 } });
    expect(await screen.findByText("Use in the last 7 days")).toBeInTheDocument();
    expect(screen.getByText("5 people, 1 chat")).toBeInTheDocument();
  });

  it("lists access, and warns when the agent's model is not allowed", async () => {
    const user = open();
    await user.click(await screen.findByRole("tab", { name: "Access" }));
    expect(items()).toEqual([
      "Contracts",
      "2 libraries you can't open",
      "1 document",
      "Ticket lookupCalls a system outside NortPole.Your workspace has switched this off.",
    ]);
    expect(screen.getByText(/treats chats as Confidential data.*: Local, Private\./)).toBeInTheDocument();
    expect(screen.getByText("The agent uses a model you can't use yourself. Its kind: Cloud.")).toBeInTheDocument();
    expect(screen.getByText(/so the agent can't answer now/)).toBeInTheDocument();
  });

  it("does not present pack results as results of the agent's chats", async () => {
    const run = { model_name: "small", route_kind: "local" as const, cases_total: 6, run_at: "2026-11-01T12:00:00Z" };
    const user = open({
      pack: {
        id: "research",
        version: "1.0.0",
        evaluations: [
          { ...run, passed: true, cases_passed: 6 },
          { ...run, passed: false, cases_passed: 5 },
        ],
      },
    });
    await user.click(await screen.findByRole("tab", { name: "Quality" }));
    expect(screen.getByText(/for the pack's workflows, not for chats with this agent/)).toBeInTheDocument();
    expect(items()).toEqual([
      "Passed: 6 of 6 cases on small (Local), Nov 1, 2026",
      "Did not pass: 5 of 6 cases on small (Local), Nov 1, 2026",
    ]);
  });

  it("says when nothing was evaluated, and lists versions with their notes", async () => {
    const user = open();
    await user.click(await screen.findByRole("tab", { name: "Quality" }));
    expect(screen.getByText("Not evaluated.")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Versions" }));
    expect(items()).toEqual([
      "Version 2, in usePublished Nov 2, 2026Shorter answers",
      "Version 1, withdrawnPublished Oct 2, 2026No note about what changed.",
    ]);
  });

  it("does not offer a chat with an agent that still has to be published", async () => {
    open({ needs_publishing: true, versions: [], current_version: null });
    expect(await screen.findByText(/has to test and publish it first/)).toBeInTheDocument();
    expect(screen.getByText("Not published yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start Chat" })).not.toBeInTheDocument();
  });

  it("gives the same answer for no access and no such agent", async () => {
    open({}, 404);
    expect(await screen.findByText("Agent not available")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See your agents" })).toHaveAttribute("href", "/app/agents");
  });

  it("does not ask the server about an address that is no agent number", async () => {
    open({}, 200, null);
    expect(screen.getByText("Agent not available")).toBeInTheDocument();
    await waitFor(() => expect(global.fetch).not.toHaveBeenCalledWith(expect.stringContaining("/persona/"), expect.anything()));
  });
});
