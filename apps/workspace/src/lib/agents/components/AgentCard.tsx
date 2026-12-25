"use client";

import AgentVerificationBadge from "./AgentVerificationBadge";
import { useNavigation } from "@opal/navigation";
import { createContext, useCallback, useContext, useMemo, useState } from "react";
import { useTranslations } from "next-intl";
import type { CatalogAgent, MinimalAgent } from "@/lib/agents/types";
import { agentCategory } from "@/lib/agents/catalogView";
import AgentAvatar from "@/refresh-components/avatars/AgentAvatar";
import { Badge, Button, SelectCard, Text, useCreateModal } from "@opal/components";
import { usePinnedAgents } from "@/lib/agents/hooks";
import { noProp } from "@/lib/utils";
import { can } from "@/lib/permissions/resource-actions";
import {
  SvgActions,
  SvgBubbleText,
  SvgCopy,
  SvgEdit,
  SvgStar,
  SvgTag,
  SvgShare,
  SvgThumbsUp,
  SvgUsers,
} from "@opal/icons";
import { useAppPosition } from "@/lib/navigation/hooks";
import { CopyAgentModal } from "@/lib/agents/components/CopyAgentModal";
import { ShareAgentModal } from "@/lib/agents/components/ShareAgentModal";
import { Content, ContentAction, Section, toast } from "@opal/layouts";
import { Hoverable } from "@opal/core";
import { cn } from "@opal/utils";
import type { IconProps } from "@opal/types";

export interface AgentCardProps {
  agent: MinimalAgent;
  /** What the catalog knows about it, once loaded. */
  facts?: CatalogAgent;
  /** The number of days `facts.people` covers. */
  usageDays?: number;
  /** Opens this agent's viewer, which the listing renders. */
  onView: () => void;
  /** This agent's viewer is open: the card keeps its focused look under it. */
  viewing?: boolean;
}

// Whether the pin icon below shows the pinned pose. A context, so the icon
// stays one component across both states and its rotation can animate: a
// component per state would remount on every toggle.
const PinnedContext = createContext(false);

/** A star that fills when the agent is starred (pinned). */
function StarIcon({ className, ...props }: IconProps) {
  const pinned = useContext(PinnedContext);
  return (
    <SvgStar
      {...props}
      className={cn(
        className,
        "transition-colors duration-200 motion-reduce:transition-none",
        pinned && "fill-current",
      )}
    />
  );
}

export function AgentCard({ agent, facts, usageDays, onView, viewing = false }: AgentCardProps) {
  const t = useTranslations("agents");
  const appPosition = useAppPosition();
  const navigation = useNavigation();
  const { pinnedAgents, togglePinnedAgent } = usePinnedAgents();
  const pinned = useMemo(
    () => pinnedAgents.some((pinnedAgent) => pinnedAgent.id === agent.id),
    [agent.id, pinnedAgents],
  );
  const shareAgentModal = useCreateModal();
  const [copying, setCopying] = useState(false);

  // A failed pin write reverts the pin; say so rather than fail silently.
  const setPinned = useCallback(
    async (next: boolean) => {
      try {
        await togglePinnedAgent(agent, next);
      } catch {
        toast.error(t("card.pinFailed.message"));
      }
    },
    [togglePinnedAgent, agent, t],
  );

  // Start chat and auto-pin unpinned agents to the sidebar
  const handleStartChat = useCallback(() => {
    if (!pinned) void setPinned(true);
    appPosition.openAgent(agent.id);
  }, [pinned, setPinned, agent, appPosition]);

  const category = agentCategory(agent);
  // Lists leave out the address of an owner this person may not see.
  const maker = agent.owner
    ? agent.owner.email?.split("@")[0] || t("card.by.colleague")
    : (agent.owner_group?.name ?? "NortPole");

  const pinButton = (
    <PinnedContext.Provider value={pinned}>
      <Button
        icon={StarIcon}
        prominence="tertiary"
        size="md"
        onClick={noProp(() => void setPinned(!pinned))}
        tooltip={pinned ? t("card.unpin.tooltip") : t("card.pin.tooltip")}
      />
    </PinnedContext.Provider>
  );

  return (
    <>
      <shareAgentModal.Provider>
        {/* Saved agents persist sharing inside the dialog itself */}
        <ShareAgentModal agentId={agent.id} />
      </shareAgentModal.Provider>
      {copying && (
        <CopyAgentModal agent={agent} onClose={() => setCopying(false)} />
      )}

      <SelectCard
        state="filled"
        padding={0}
        onClick={onView}
        interaction={viewing ? "hover" : undefined}
        // Lets the catalog's arrow keys find the cards.
        data-agent-card=""
      >
        <Hoverable.Root group="AgentCard" height="full">
          <Section
            justifyContent="between"
            alignItems="stretch"
            gap={0}
          >
            <Section gap={0} padding={1} alignItems="stretch" height="fit">
              <div className="min-w-0 wrap-anywhere">
                <ContentAction
                  font="main-content-emphasis"
                  icon={(props) => <AgentAvatar agent={agent} {...props} />}
                  title={agent.name}
                  padding={1.5}
                />
              </div>
              <div className="px-2">
                <Section flexDirection="row" justifyContent="between" height="fit" gap={1}>
                  <Text as="p" font="secondary-body" color="text-03" maxLines={1}>
                    {`${t("card.by.label")} ${maker}`}
                  </Text>
                  <Section flexDirection="row" width="fit" height="fit" gap={0}>
                    {can(agent, "edit") && (
                      <Hoverable.Item group="AgentCard">
                        <Button
                          icon={SvgEdit}
                          prominence="tertiary"
                          size="md"
                          onClick={noProp(() =>
                            navigation.go(`/app/agents/edit/${agent.id}`),
                          )}
                          tooltip={t("card.edit.tooltip")}
                        />
                      </Hoverable.Item>
                    )}
                    {can(agent, "share") && (
                      <Hoverable.Item group="AgentCard">
                        <Button
                          icon={SvgShare}
                          prominence="tertiary"
                          size="md"
                          onClick={noProp(() => shareAgentModal.toggle(true))}
                          tooltip={t("card.share.tooltip")}
                        />
                      </Hoverable.Item>
                    )}
                    {can(agent, "copy") && (
                      <Hoverable.Item group="AgentCard">
                        <Button
                          icon={SvgCopy}
                          prominence="tertiary"
                          size="md"
                          onClick={noProp(() => setCopying(true))}
                          tooltip={t("card.copy.tooltip")}
                        />
                      </Hoverable.Item>
                    )}
                    <Hoverable.Item group="AgentCard" revealed={pinned}>
                      {pinButton}
                    </Hoverable.Item>
                  </Section>
                </Section>
              </div>
              {agent.description && (
                <div className="px-2 pb-2 wrap-anywhere">
                  <Text
                    as="p"
                    font="secondary-body"
                    color="text-03"
                    maxLines={3}
                    overflowTooltip
                  >
                    {agent.description}
                  </Text>
                </div>
              )}
            </Section>

            {/* Footer section - bg-background-tint-01 */}
            <Section
              flexDirection="row"
              justifyContent="between"
              alignItems="end"
              height="fit"
              gap={1}
              padding={1}
              className="bg-background-tint-01"
            >
              {/* Left side - creator and actions. Section pads evenly, so
                  the uneven padding sits on a plain wrapper. */}
              <div className="px-2 py-1">
                <Section alignItems="stretch" width="auto" height="fit" gap={1}>
                  {(agent.company_verified_version != null || category) && (
                    <Section flexDirection="row" justifyContent="start" height="fit" gap={1} wrap>
                      {agent.company_verified_version != null && <AgentVerificationBadge version={agent.company_verified_version} />}
                      {category && <Badge icon={SvgTag} title={category.name} />}
                    </Section>
                  )}
                  <Content
                    font="secondary-body"
                    icon={SvgActions}
                    title={t("card.actionsCount.label", {
                      count: agent.tools.length,
                    })}
                    titleColor="text-03"
                  />
                  {facts?.people != null && usageDays !== undefined && (
                    <Content
                      font="secondary-body"
                      icon={SvgUsers}
                      title={t("card.people.label", { count: facts.people, days: usageDays })}
                      titleColor="text-03"
                    />
                  )}
                  {facts?.helpful && (
                    <Content
                      font="secondary-body"
                      icon={SvgThumbsUp}
                      title={t("card.helpful.label", { ...facts.helpful })}
                      titleColor="text-03"
                    />
                  )}
                </Section>
              </div>

              {/* Right side - Start Chat button */}
              <Button
                prominence="secondary"
                rightIcon={SvgBubbleText}
                onClick={noProp(handleStartChat)}
              >
                {t("card.startChat.label")}
              </Button>
            </Section>
          </Section>
        </Hoverable.Root>
      </SelectCard>
    </>
  );
}
