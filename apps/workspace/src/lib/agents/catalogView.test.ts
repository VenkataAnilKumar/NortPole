import {
  catalogQuery,
  parseCatalogView,
  sortAgents,
  withLabel,
  type AgentSort,
} from "@/lib/agents/catalogView";
import type { CatalogAgent, MinimalAgent } from "@/lib/agents/types";

const parse = (query: string) => parseCatalogView(new URLSearchParams(query));

function agent(id: number, name: string, verified: number | null = null) {
  return { id, name, company_verified_version: verified } as MinimalAgent;
}
function facts(id: number, people: number | null, updated_at: string | null): [number, CatalogAgent] {
  return [id, { id, people, updated_at, pack_passed: false, helpful: null }];
}

describe("the link", () => {
  it("keeps every part of the view", () => {
    const query =
      "q=contract+%26+law&tab=mine&sort=used&category=4&quality=verified%2Cevaluated&input=spreadsheet&by=a%2Cb&actions=tool%3A1%2Cmcp%3A2";
    expect(parse(query)).toEqual({
      q: "contract & law",
      tab: "mine",
      sort: "used",
      category: 4,
      quality: ["verified", "evaluated"],
      input: "spreadsheet",
      creators: ["a", "b"],
      actions: ["tool:1", "mcp:2"],
    });
    expect(catalogQuery(parse(query))).toBe(query);
  });

  it("is plain for the plain catalog, and drops what it does not know", () => {
    expect(catalogQuery(parse(""))).toBe("");
    expect(catalogQuery(parse("tab=all&sort=owner&category=1e3&quality=best&input=pdf&other=1"))).toBe("");
  });
});

describe("the order", () => {
  const agents = [agent(1, "beta"), agent(2, "Alpha"), agent(3, "gamma", 1), agent(4, "delta"), agent(5, "Émile")];
  const known = new Map([
    facts(1, 7, "2026-12-01T00:00:00Z"),
    facts(2, null, "2026-12-03T00:00:00+02:00"),
    facts(3, 5, "2026-11-01T00:00:00Z"),
    facts(4, null, "2026-12-02T23:00:00Z"),
    facts(5, null, null),
  ]);

  it.each<[AgentSort, number[]]>([
    ["recommended", [3, 4, 2, 1, 5]],
    // Agents 2, 4 and 5 have too few people to say, so they keep the recommended order.
    ["used", [1, 3, 4, 2, 5]],
    ["updated", [4, 2, 1, 3, 5]],
    ["name", [2, 1, 4, 5, 3]],
  ])("by %s", (sort, order) => {
    expect(sortAgents(agents, known, sort).map((a) => a.id)).toEqual(order);
    expect(sortAgents([...agents].reverse(), known, sort).map((a) => a.id)).toEqual(order);
    expect(agents[0]?.id).toBe(1);
  });

  it("is newest first when nothing is known", () => {
    expect(sortAgents(agents.slice(0, 2), new Map(), "used").map((a) => a.id)).toEqual([2, 1]);
  });
});

it("gives an agent one category at most", () => {
  const all = [
    { id: 1, name: "Legal", is_category: true },
    { id: 2, name: "Sales", is_category: true },
    { id: 3, name: "draft" },
  ];
  expect(withLabel([1, 3], all[1]!, all)).toEqual([3, 2]);
  expect(withLabel([1], all[2]!, all)).toEqual([1, 3]);
  expect(withLabel([1, 3], all[2]!, all)).toEqual([1, 3]);
  expect(withLabel([3, 1], all[0]!, all)).toEqual([3, 1]);
});
