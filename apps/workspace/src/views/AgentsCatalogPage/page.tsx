"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { AgentCard, AgentViewer } from "@/lib/agents/components";
import { useUser } from "@/providers/UserProvider";
import { hasPermission } from "@/lib/permissions/utils";
import { Permission } from "@/lib/types";
import { checkUserOwnsAgent } from "@/lib/agents/utils";
import { createAgentCatalogMatcher } from "@/lib/agents/catalogSearch";
import {
  AGENT_TABS,
  agentCategory,
  factsById,
  hasQuality,
  sortAgents,
  type AgentsTab,
} from "@/lib/agents/catalogView";
import { getAgentInputType } from "@/lib/agents/pilots";
import {
  useAgentCatalog,
  useAgentLabels,
  useAgents,
  usePinnedAgents,
} from "@/lib/agents/hooks";
import type { CatalogAgent, MinimalAgent } from "@/lib/agents/types";
import { useCatalogView } from "@/lib/agents/useCatalogView";
import { Section, SettingsLayouts } from "@opal/layouts";
import { GridSearchInput, NoItems, NoResults } from "@/lib/common/components";
import { useSearchableGrid } from "@opal/hooks";
import { useNavigation } from "@opal/navigation";
import { Button, EndOfList, Tabs, Text } from "@opal/components";
import { SvgNortPoleOctagon, SvgPlus } from "@opal/icons";
import { useAgentsFilters } from "@/sections/agents/AgentsFilters";
import { AgentInputFilter } from "@/sections/agents/AgentInputFilter";
import {
  AgentCategoryFilter,
  AgentQualityFilter,
  AgentSortMenu,
} from "@/sections/agents/AgentCatalogControls";

interface AgentsSectionProps {
  title?: string;
  description?: string;
  agents: MinimalAgent[];
  facts: Map<number, CatalogAgent>;
  /** The number of days the cards count use over. */
  usageDays: number | undefined;
  /** The agent whose viewer is open, if any. */
  viewedAgentId: number | null;
  onView: (agentId: number) => void;
}

function AgentsSection({
  title,
  description,
  agents,
  facts,
  usageDays,
  viewedAgentId,
  onView,
}: AgentsSectionProps) {
  if (agents.length === 0) return null;

  return (
    <div className="flex flex-col gap-4">
      {title && (
        <div>
          <Text as="p" font="heading-section" color="text-05">
            {title}
          </Text>
          <Text as="p" font="secondary-body" color="text-03">
            {description ?? ""}
          </Text>
        </div>
      )}
      <div className="w-full grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 auto-rows-[minmax(9.5rem,auto)] gap-2">
        {agents.map((agent) => (
          <AgentCard
            key={agent.id}
            agent={agent}
            facts={facts.get(agent.id)}
            usageDays={usageDays}
            viewing={agent.id === viewedAgentId}
            onView={() => onView(agent.id)}
          />
        ))}
      </div>
    </div>
  );
}

// Drawing hundreds of cards makes every click slow.
const CARDS_AT_ONCE = 60;

// e2e locator, not user copy.
const NEW_AGENT_BUTTON_ARIA_LABEL = "AgentsPage/new-agent-button";

function isCompanyAgent(agent: MinimalAgent) {
  return agent.is_public && agent.is_listed;
}

export default function AgentsCatalogPage() {
  const t = useTranslations("agents");
  const { agents, isLoading, error } = useAgents();
  const { user, permissions } = useUser();
  const navigation = useNavigation();
  const canCreateAgent = hasPermission(permissions, Permission.ADD_AGENTS);
  const { catalog, isLoading: factsLoading } = useAgentCatalog();
  const facts = useMemo(() => factsById(catalog), [catalog]);
  const { labels } = useAgentLabels();
  const [view, setView] = useCatalogView();
  const searchQuery = view.q;
  const setSearchQuery = (q: string) => setView({ q });
  // One viewer for the listing, so the id lives here rather than in whichever
  // card happened to be clicked.
  const [viewedAgentId, setViewedAgentId] = useState<number | null>(null);
  // The card that opened the viewer: focus goes back to it on close, so Tab
  // and the arrows carry on from where the user was.
  const viewerOpenerRef = useRef<HTMLElement | null>(null);
  function openViewer(agentId: number) {
    const opener = document.activeElement;
    viewerOpenerRef.current = opener instanceof HTMLElement ? opener : null;
    setViewedAgentId(agentId);
  }
  function closeViewer() {
    setViewedAgentId(null);
    const opener = viewerOpenerRef.current;
    viewerOpenerRef.current = null;
    // After the dialog unmounts and its own focus handling runs.
    requestAnimationFrame(() => opener?.focus());
  }
  const { pinnedAgents } = usePinnedAgents();
  const starredIds = useMemo(
    () => new Set(pinnedAgents.map((a) => a.id)),
    [pinnedAgents],
  );

  const nonBuiltinAgents = useMemo(
    () => agents.filter((a) => !a.builtin_persona),
    [agents],
  );

  let initialTab: AgentsTab = "company";
  if (!view.tab && !nonBuiltinAgents.some(isCompanyAgent)) {
    if (nonBuiltinAgents.some((agent) => !agent.is_public && !checkUserOwnsAgent(user, agent))) {
      initialTab = "shared";
    } else if (nonBuiltinAgents.some((agent) => checkUserOwnsAgent(user, agent))) {
      initialTab = "mine";
    } else if (nonBuiltinAgents.some((agent) => starredIds.has(agent.id))) {
      initialTab = "starred";
    }
  }
  const activeTab = view.tab ?? initialTab;

  const { filtered: agentsFilteredByFilters, filterBar } =
    useAgentsFilters(nonBuiltinAgents, { selection: view, onChange: setView });

  // A category that was deleted, or that none of this person's agents is in, filters nothing.
  const categories = useMemo(() => {
    const used = new Set(nonBuiltinAgents.map((a) => agentCategory(a)?.id));
    return (labels ?? [])
      .filter((label) => label.is_category && used.has(label.id))
      .sort((a, b) => a.name.localeCompare(b.name));
  }, [labels, nonBuiltinAgents]);
  const category = categories.some((c) => c.id === view.category)
    ? view.category
    : null;

  // Everything but the category, so that the category menu can say how many agents each one has here.
  const agentsInAnyCategory = useMemo(() => {
    const matchesQuery = createAgentCatalogMatcher(searchQuery);
    return agentsFilteredByFilters.filter((agent) => {
      if (!matchesQuery(agent)) return false;
      if (view.input !== "all" && getAgentInputType(agent) !== view.input) return false;
      if (!view.quality.every((q) => hasQuality(agent, facts.get(agent.id), q))) return false;

      const owned = checkUserOwnsAgent(user, agent);
      switch (activeTab) {
        case "starred":
          return starredIds.has(agent.id);
        case "mine":
          return owned;
        case "shared":
          return !owned && !agent.is_public;
        case "company":
          return isCompanyAgent(agent);
      }
    });
  }, [agentsFilteredByFilters, searchQuery, view.input, view.quality, facts, activeTab, user, starredIds]);

  const allAgents = useMemo(
    () =>
      sortAgents(
        category === null
          ? agentsInAnyCategory
          : agentsInAnyCategory.filter((a) => agentCategory(a)?.id === category),
        facts,
        view.sort,
      ),
    [agentsInAnyCategory, category, facts, view.sort],
  );
  const agentCount = allAgents.length;
  // Another view starts at its first cards again.
  const viewKey = JSON.stringify([view, activeTab]);
  const [shown, setShown] = useState({ viewKey, cards: CARDS_AT_ONCE });
  const cardsShown = shown.viewKey === viewKey ? shown.cards : CARDS_AT_ONCE;

  // "Show more" moves down or goes away, so the keyboard goes on at the first card it added.
  const firstNewCard = useRef<number | null>(null);
  useEffect(() => {
    if (firstNewCard.current === null) return;
    document.querySelectorAll<HTMLElement>("[data-agent-card]")[firstNewCard.current]?.focus();
    firstNewCard.current = null;
  });
  // On a phone the tabs are wider than the screen.
  const tabs = useRef<HTMLDivElement>(null);
  useEffect(() => {
    tabs.current?.querySelector("[role='tab'][aria-selected='true']")?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [activeTab, isLoading, factsLoading]);

  const search = useSearchableGrid({
    query: searchQuery,
    setQuery: setSearchQuery,
    itemSelector: "[data-agent-card]",
  });

  return (
    <SettingsLayouts.Root
      // Without the facts, the cards would change places as soon as they come.
      loading={isLoading || factsLoading}
      // A failed refresh keeps the agents already shown.
      error={!!error && agents.length === 0}
      data-testid="AgentsPage/container"
      aria-label={t("navigation.page.ariaLabel")}
    >
      <AgentViewer agentId={viewedAgentId} onClose={closeViewer} />
      <SettingsLayouts.Header
        icon={SvgNortPoleOctagon}
        title={t("navigation.header.title")}
        description={t("navigation.header.description")}
        actions={[
          <Button
            key="primary"
            {...(canCreateAgent ? navigation.linkTo("/app/agents/create") : {})}
            icon={SvgPlus}
            aria-label={NEW_AGENT_BUTTON_ARIA_LABEL}
            disabled={!canCreateAgent}
            tooltip={
              !canCreateAgent
                ? t("navigation.newAgent.noPermission.tooltip")
                : undefined
            }
          >
            {t("navigation.newAgent.label")}
          </Button>,
        ]}
      >
        <div className="flex flex-col gap-2">
          <div className="flex flex-col gap-2 lg:flex-row lg:items-center">
            <div className="flex-2">
              <GridSearchInput
                search={search}
                item={t("navigation.empty.item")}
                value={searchQuery}
                onChange={setSearchQuery}
              />
            </div>
            <div ref={tabs} className="min-w-0 overflow-x-auto lg:shrink-0">
              <Tabs
                value={activeTab}
                onValueChange={(value) => {
                  const tab = AGENT_TABS.find((option) => option === value);
                  if (tab) setView({ tab });
                }}
              >
                <Tabs.List>
                  {AGENT_TABS.map(
                    (tab) => (
                      <Tabs.Trigger key={tab} value={tab}>
                        {t(`navigation.tabs.${tab}.label`)}
                      </Tabs.Trigger>
                    ),
                  )}
                </Tabs.List>
                {/* The list below is filtered by these tabs; each tab gets a panel so its aria-controls points at
                    something real. The panel only names what the list shows. */}
                {AGENT_TABS.map(
                  (tab) => (
                    <Tabs.Content key={tab} value={tab} keepMounted>
                      <span className="sr-only">
                        {t(`navigation.tabs.${tab}.label`)}
                      </span>
                    </Tabs.Content>
                  ),
                )}
              </Tabs>
            </div>
          </div>
          <Section flexDirection="row" justifyContent="start" height="fit" gap={2} wrap>
            {categories.length > 0 && (
              <AgentCategoryFilter
                categories={categories}
                agents={agentsInAnyCategory}
                value={category}
                onChange={(next) => setView({ category: next })}
              />
            )}
            <AgentQualityFilter
              value={view.quality}
              onChange={(quality) => setView({ quality })}
            />
            {filterBar}
            <AgentInputFilter value={view.input} onChange={(input) => setView({ input })} />
            <AgentSortMenu
              value={view.sort}
              usageDays={catalog?.usage_days ?? 30}
              onChange={(sort) => setView({ sort })}
            />
          </Section>
        </div>
      </SettingsLayouts.Header>

      {/* Agents List */}
      <SettingsLayouts.Body>
        {/* A typed search reads as "nothing matched" even when there are no
            agents at all: that is what the user just asked. Without one, an
            empty list is either no agents at all, or the tab and filters
            leaving none. */}
        {agentCount === 0 && searchQuery.trim() !== "" ? (
          <NoResults item={t("navigation.empty.item")} />
        ) : agentCount === 0 ? (
          <NoItems
            item={t("navigation.empty.item")}
            description={
              nonBuiltinAgents.length === 0
                ? t("navigation.empty.description")
                : t("navigation.empty.filteredDescription")
            }
          />
        ) : (
          // A real box, not `contents`: in keyboard mode the cards ignore the
          // pointer, and moving it has to reach this element to end the mode.
          <div ref={search.gridRef} className="flex w-full flex-col gap-8">
            <AgentsSection
              agents={allAgents.slice(0, cardsShown)}
              facts={facts}
              usageDays={catalog?.usage_days}
              viewedAgentId={viewedAgentId}
              onView={openViewer}
            />
            {agentCount > cardsShown && (
              <Section height="fit">
                <Button
                  prominence="secondary"
                  onClick={() => {
                    firstNewCard.current = cardsShown;
                    setShown({ viewKey, cards: cardsShown + CARDS_AT_ONCE });
                  }}
                >
                  {t("navigation.showMore.label", { count: agentCount - cardsShown })}
                </Button>
              </Section>
            )}
            <EndOfList
              paddingParallel={4}
              paddingPerpendicular={2}
              title={t("navigation.countSeparator.label", {
                count: agentCount,
              })}
            />
          </div>
        )}
      </SettingsLayouts.Body>
    </SettingsLayouts.Root>
  );
}
