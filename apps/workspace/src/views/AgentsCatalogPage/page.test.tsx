import { SWRConfig } from "swr";
import { act, render, screen, setupUser, waitFor, within } from "@tests/setup/test-utils";
import AgentsCatalogPage from "@/views/AgentsCatalogPage/page";

const mockListeners = new Set<() => void>();
const mockGo = jest.fn((href: string) => follow(href));
function follow(href: string) {
  window.history.replaceState(null, "", href);
  mockListeners.forEach((listener) => listener());
}
jest.mock("@opal/navigation", () => {
  const { useMemo, useSyncExternalStore } = jest.requireActual<typeof import("react")>("react");
  const navigation = { go: (...args: [string]) => mockGo(...args), linkTo: (href: string) => ({ href, onClick: jest.fn() }) };
  return {
    ...jest.requireActual("@opal/navigation"),
    useNavigation: () => navigation,
    useSearchParams: () => {
      const query = useSyncExternalStore(
        (listener) => {
          mockListeners.add(listener);
          return () => mockListeners.delete(listener);
        },
        () => window.location.search
      );
      return useMemo(() => new URLSearchParams(query), [query]);
    },
  };
});
jest.mock("@/lib/navigation/hooks", () => ({ useAppPosition: () => ({ openAgent: jest.fn() }) }));

const LEGAL = { id: 1, name: "Legal", is_category: true };
const SALES = { id: 2, name: "Sales", is_category: true };
const UNUSED = { id: 3, name: "Finance", is_category: true };
const FREE = { id: 4, name: "urgent", is_category: false };
const agent = (id: number, name: string, fields = {}) => ({
  id, name, description: "", tools: [], starter_messages: null, document_sets: [], is_public: true, is_listed: true,
  builtin_persona: false, labels: [], owner: null, permissions: [], ...fields,
});
const AGENTS = [
  agent(11, "Contract helper", { labels: [LEGAL, FREE], company_verified_version: 2 }),
  agent(12, "Clause finder", { labels: [LEGAL] }),
  agent(13, "Deal desk", { labels: [SALES] }),
];
const FACTS = [
  { id: 11, updated_at: null, pack_passed: false, people: null, helpful: null },
  { id: 12, updated_at: null, pack_passed: true, people: 5, helpful: { percent: 90, answers: 10 } },
  { id: 13, updated_at: null, pack_passed: false, people: 9, helpful: null },
];

function open(query = "", factsStatus = 200, agents = AGENTS) {
  window.history.replaceState(null, "", `/app/agents?${query}`);
  mockGo.mockClear();
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const ok = !url.endsWith("/catalog") || factsStatus === 200;
    return {
      ok,
      status: ok ? 200 : factsStatus,
      json: async () =>
        url.endsWith("/catalog") ? { usage_days: 30, helpful_days: 90, agents: FACTS }
        : url.endsWith("/labels") ? [SALES, FREE, UNUSED, LEGAL]
        : url.endsWith("/api/persona") ? agents
        : [],
    };
  }) as unknown as typeof fetch;
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <AgentsCatalogPage />
    </SWRConfig>
  );
  return setupUser();
}

const cards = () =>
  Array.from(document.querySelectorAll("[data-agent-card]")).map(
    (card) => AGENTS.find((a) => card.textContent?.includes(a.name))?.name
  );

it("shows the verified agent first and says only what is known", async () => {
  open();
  await screen.findByText("Contract helper");
  expect(cards()).toEqual(["Contract helper", "Deal desk", "Clause finder"]);
  const [first, , last] = Array.from(document.querySelectorAll<HTMLElement>("[data-agent-card]"));
  expect(within(last!).getByText("5 people in 30 days")).toBeInTheDocument();
  expect(within(last!).getByText("90% helpful (10 ratings)")).toBeInTheDocument();
  expect(first).toHaveTextContent("Legal");
  expect(first).not.toHaveTextContent(/people|helpful/);
});

it("opens a link as it was left", async () => {
  open("category=1&sort=used&quality=evaluated");
  await screen.findByText("Clause finder");
  expect(cards()).toEqual(["Clause finder"]);
  expect(screen.getByText("Sort: Most used")).toBeInTheDocument();
  expect(screen.getByText("Evaluation passed")).toBeInTheDocument();
});

it("browses by category, counts only what the other filters let through, and writes the link", async () => {
  const user = open("quality=verified");
  await user.click(await screen.findByText("All categories"));
  const legal = await screen.findByRole("option", { name: /Legal/ });
  expect(legal).toHaveTextContent("1 agent");
  expect(screen.getByRole("option", { name: /Sales/ })).toHaveTextContent("0 agents");
  // A label is not a category, and a category without any of this person's agents is left out.
  expect(screen.queryByRole("option", { name: /urgent|Finance/ })).not.toBeInTheDocument();
  await user.click(legal);
  expect(mockGo).toHaveBeenLastCalledWith("/app/agents?category=1&quality=verified", { replace: true, shallow: true, scroll: false });
  expect(cards()).toEqual(["Contract helper"]);
});

it("ignores a category that is gone", async () => {
  open("category=99");
  await screen.findByText("Deal desk");
  expect(cards()).toHaveLength(3);
});

it("writes a search once typing pauses, keeps the space, and follows a link that clears it", async () => {
  const user = open("sort=name");
  const search = await screen.findByPlaceholderText(/Search agents/);
  await user.type(search, "deal ");
  expect(cards()).toEqual(["Deal desk"]);
  expect(mockGo).not.toHaveBeenCalled();
  await waitFor(() => expect(mockGo).toHaveBeenCalledTimes(1));
  expect(mockGo.mock.calls[0]?.[0]).toBe("/app/agents?q=deal&sort=name");
  expect(search).toHaveValue("deal ");
  act(() => follow("/app/agents"));
  expect(search).toHaveValue("");
  expect(cards()).toHaveLength(3);
});

it("still lists the agents when the facts can't be loaded", async () => {
  open("sort=used", 500);
  await screen.findByText("Contract helper");
  expect(cards()).toEqual(["Contract helper", "Deal desk", "Clause finder"]);
});

it("keeps a change that the screen has not caught up with", async () => {
  const user = open();
  await screen.findByText("Deal desk");
  // The address already holds another click.
  window.history.replaceState(null, "", "/app/agents?sort=used");
  await user.click(screen.getByText("All categories"));
  await user.click(await screen.findByRole("option", { name: /Legal/ }));
  expect(mockGo.mock.calls[0]?.[0]).toBe("/app/agents?sort=used&category=1");
});

it("draws many agents in parts, and starts again for another view", async () => {
  const user = open("", 200, Array.from({ length: 70 }, (_, i) => agent(100 + i, `Agent ${i}`)));
  const count = () => document.querySelectorAll("[data-agent-card]").length;
  await user.click(await screen.findByRole("button", { name: "Show more (10 left)" }));
  expect(count()).toBe(70);
  expect(screen.queryByRole("button", { name: /Show more/ })).not.toBeInTheDocument();
  act(() => follow("/app/agents?sort=name"));
  expect(count()).toBe(60);
  expect(screen.getByText("70 Agents")).toBeInTheDocument();
});
