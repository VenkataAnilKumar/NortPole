import type { AgentCatalog, AgentLabel, CatalogAgent, MinimalAgent } from "./types";

export const AGENT_TABS = ["starred", "mine", "shared", "company"] as const;
export const AGENT_SORTS = ["recommended", "used", "updated", "name"] as const;
export const AGENT_QUALITIES = ["verified", "evaluated"] as const;
const INPUT_TYPES = ["knowledge", "spreadsheet", "meetingNotes"] as const;

export type AgentsTab = (typeof AGENT_TABS)[number];
export type AgentSort = (typeof AGENT_SORTS)[number];
export type AgentQuality = (typeof AGENT_QUALITIES)[number];

/** What the catalog shows. All of it is in the link, so a reload, Back or a shared link shows the same. */
export interface CatalogView {
  q: string;
  /** Null until someone picks one: the page then opens the first tab that has agents. */
  tab: AgentsTab | null;
  sort: AgentSort;
  category: number | null;
  quality: AgentQuality[];
  input: (typeof INPUT_TYPES)[number] | "all";
  creators: string[];
  actions: string[];
}

const list = (value: string | null) => (value ? value.split(",") : []);

/** Reads a link. Anything it does not know, it leaves out. */
export function parseCatalogView(params: Pick<URLSearchParams, "get">): CatalogView {
  const oneOf = <T extends string>(options: readonly T[], name: string) =>
    options.find((option) => option === params.get(name));
  const category = params.get("category") ?? "";
  const quality = list(params.get("quality"));
  return {
    q: params.get("q") ?? "",
    tab: oneOf(AGENT_TABS, "tab") ?? null,
    sort: oneOf(AGENT_SORTS, "sort") ?? "recommended",
    category: /^\d{1,9}$/.test(category) ? Number(category) : null,
    quality: AGENT_QUALITIES.filter((option) => quality.includes(option)),
    input: oneOf(INPUT_TYPES, "input") ?? "all",
    creators: list(params.get("by")),
    actions: list(params.get("actions")),
  };
}

/** The query of the link, with only what differs from the plain catalog. */
export function catalogQuery(view: CatalogView): string {
  const params = new URLSearchParams();
  const set = (name: string, value: string | null) => value && params.set(name, value);
  set("q", view.q.trim());
  set("tab", view.tab);
  set("sort", view.sort === "recommended" ? null : view.sort);
  set("category", view.category === null ? null : String(view.category));
  set("quality", view.quality.join(","));
  set("input", view.input === "all" ? null : view.input);
  set("by", view.creators.join(","));
  set("actions", view.actions.join(","));
  return params.toString();
}

export function agentCategory(agent: MinimalAgent): AgentLabel | undefined {
  return agent.labels?.find((label) => label.is_category);
}

export function factsById(catalog: AgentCatalog | undefined): Map<number, CatalogAgent> {
  return new Map(catalog?.agents.map((facts) => [facts.id, facts]));
}

export function hasQuality(agent: MinimalAgent, facts: CatalogAgent | undefined, quality: AgentQuality): boolean {
  return quality === "verified" ? agent.company_verified_version != null : Boolean(facts?.pack_passed);
}

/**
 * A sorted copy. Agents that the chosen order can't tell apart keep the recommended order: verified first, then
 * recently updated. Agents that fewer than five people used are all alike, so their order says nothing about their use.
 */
export function sortAgents(agents: MinimalAgent[], facts: Map<number, CatalogAgent>, sort: AgentSort): MinimalAgent[] {
  const updated = (agent: MinimalAgent) => Date.parse(facts.get(agent.id)?.updated_at ?? "") || 0;
  const verified = (agent: MinimalAgent) => Number(agent.company_verified_version != null);
  const people = (agent: MinimalAgent) => facts.get(agent.id)?.people ?? 0;
  return [...agents].sort(
    (a, b) =>
      (sort === "name" ? a.name.localeCompare(b.name) : 0) ||
      (sort === "used" ? people(b) - people(a) : 0) ||
      (sort === "updated" ? updated(b) - updated(a) : 0) ||
      verified(b) - verified(a) ||
      updated(b) - updated(a) ||
      b.id - a.id
  );
}

/** The labels of an agent after adding one. A category takes the place of the one before it. */
export function withLabel(ids: number[], added: AgentLabel, all: AgentLabel[]): number[] {
  const kept = added.is_category
    ? ids.filter((id) => !all.some((label) => label.id === id && label.is_category))
    : ids;
  return kept.includes(added.id) ? kept : [...kept, added.id];
}
