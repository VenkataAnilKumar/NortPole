"use client";

import { use } from "react";
import { useTranslations } from "next-intl";
import { Button } from "@opal/components";
import { SettingsLayouts } from "@opal/layouts";
import { useNavigation } from "@opal/navigation";
import { useAgent } from "@/lib/agents/hooks";
import { FetchError } from "@/lib/fetcher";
import { can } from "@/lib/permissions/resource-actions";
import AgentEditorPage from "@/views/AgentEditorPage/page";
import AgentEditorLoading from "@/views/AgentEditorPage/loading";
import { AgentUnavailable } from "@/views/AgentPage/page";

export interface PageProps {
  params: Promise<{ id: string }>;
}

export default function Page(props: PageProps) {
  const t = useTranslations("agents.page.noEdit");
  const navigation = useNavigation();
  const agentId = parseInt(use(props.params).id);
  const { agent, isLoading, error, refresh } = useAgent(isNaN(agentId) ? null : agentId);

  if (isNaN(agentId)) return <AgentUnavailable />;
  if (isLoading) return <AgentEditorLoading />;
  if (!agent) {
    if (!error || (error instanceof FetchError && [403, 404].includes(error.status))) return <AgentUnavailable />;
    return (
      <SettingsLayouts.Root error>
        <SettingsLayouts.Header title={t("page")} />
        <SettingsLayouts.Body>{null}</SettingsLayouts.Body>
      </SettingsLayouts.Root>
    );
  }
  // The server refuses the change too; this says so before anything is typed.
  if (!can(agent, "edit")) {
    return (
      <SettingsLayouts.Root>
        <SettingsLayouts.Header title={t("title", { name: agent.name })} description={t("description")} />
        <SettingsLayouts.Body>
          <div>
            <Button prominence="secondary" {...navigation.linkTo(`/app/agents/${agent.id}`)}>
              {t("open")}
            </Button>
          </div>
        </SettingsLayouts.Body>
      </SettingsLayouts.Root>
    );
  }
  return <AgentEditorPage agent={agent} refreshAgent={refresh} />;
}
