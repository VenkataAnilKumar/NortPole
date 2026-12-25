"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useFormatter, useTranslations } from "next-intl";
import { Button, Card, MessageCard, Tabs, Text } from "@opal/components";
import { Section, SettingsLayouts } from "@opal/layouts";
import { useNavigation, wasOpenedInApp } from "@opal/navigation";
import { SvgBubbleText, SvgCopy, SvgEdit } from "@opal/icons";
import AgentAvatar from "@/refresh-components/avatars/AgentAvatar";
import { CopyAgentModal } from "@/lib/agents/components";
import AgentVerificationBadge from "@/lib/agents/components/AgentVerificationBadge";
import { useAgent, useAgentAbout } from "@/lib/agents/hooks";
import type { AgentAbout, FullAgent } from "@/lib/agents/types";
import { FetchError } from "@/lib/fetcher";
import { useAppPosition } from "@/lib/navigation/hooks";
import { can } from "@/lib/permissions/resource-actions";

const COUNTED = ["folders", "documents", "files"] as const;
const DATE = { dateStyle: "medium" } as const;

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex w-full flex-col gap-2 wrap-anywhere">
      <Text as="h2" font="main-content-emphasis" color="text-05">
        {title}
      </Text>
      {children}
    </section>
  );
}

function Line({ children }: { children: string }) {
  return (
    <Text as="p" color="text-04">
      {children}
    </Text>
  );
}

function Lines({ lines }: { lines: string[] }) {
  return (
    <ul className="list-disc ps-5">
      {lines.map((line) => (
        <li key={line}>
          <Text color="text-04">{line}</Text>
        </li>
      ))}
    </ul>
  );
}

interface PartProps {
  agent: FullAgent;
  about: AgentAbout;
}

function Overview({ agent, about }: PartProps) {
  const t = useTranslations("agents.page");
  const viewer = useTranslations("agents.modals.viewer");
  const format = useFormatter();
  const current = about.versions.find((v) => v.status === "current");
  const { usage } = about;
  const from = agent.copied_from;
  const facts: [string, string][] = [
    [
      t("overview.version.title"),
      current
        ? t("overview.version.current", {
            version: current.version,
            date: format.dateTime(new Date(current.published_at), DATE),
          })
        : t(
            about.needs_publishing
              ? "overview.version.unpublished"
              : "overview.version.none"
          ),
    ],
    [
      t("overview.maintainer.title"),
      agent.owner?.email ?? agent.owner_group?.name ?? "NortPole",
    ],
    [t("overview.audience.title"), t(`overview.audience.${about.audience}`)],
  ];
  if (usage) {
    facts.push([
      t("overview.usage.title", { days: usage.days }),
      usage.people === null || usage.chats === null
        ? t("overview.usage.few")
        : t("overview.usage.totals", {
            people: usage.people,
            chats: usage.chats,
          }),
    ]);
  }
  return (
    <Section gap={6} alignItems="start" height="fit">
      {agent.company_verified_version != null && (
        <AgentVerificationBadge version={agent.company_verified_version} />
      )}
      <dl className="grid w-full grid-cols-1 gap-4 wrap-anywhere sm:grid-cols-2">
        {facts.map(([name, value]) => (
          <div key={name}>
            <dt>
              <Text font="secondary-body" color="text-03">
                {name}
              </Text>
            </dt>
            <dd>
              <Text color="text-05">{value}</Text>
            </dd>
          </div>
        ))}
      </dl>
      {from && (
        <Line>
          {from.version === null
            ? viewer("copiedFrom.label", { name: from.name })
            : viewer("copiedFrom.versionLabel", {
                name: from.name,
                version: from.version,
              })}
        </Line>
      )}
    </Section>
  );
}

function Access({ about }: PartProps) {
  const t = useTranslations("agents.page.access");
  const { reads, tools, model } = about;
  const listed = [
    ...reads.libraries.map((library) => library.name),
    ...(reads.hidden_libraries > 0
      ? [t("reads.hidden", { count: reads.hidden_libraries })]
      : []),
    ...COUNTED.filter((kind) => reads[kind] > 0).map((kind) =>
      t(`reads.${kind}`, { count: reads[kind] })
    ),
  ];
  const names = (kinds: AgentAbout["model"]["allowed_kinds"]) =>
    kinds.map((kind) => t(`kind.${kind}`)).join(", ");
  return (
    <Section gap={8} alignItems="start" height="fit">
      <Block title={t("reads.title")}>
        <Line>{t(`reads.${reads.scope}`)}</Line>
        {listed.length > 0 && <Lines lines={listed} />}
      </Block>
      <Block title={t("tools.title")}>
        {tools.length === 0 ? (
          <Line>{t("tools.none")}</Line>
        ) : (
          <ul className="flex w-full flex-col gap-2">
            {tools.map((tool, index) => (
              <li key={index}>
                <Card border="solid" rounding={4} padding={3}>
                  <Text as="p" font="main-ui-action" color="text-05">
                    {tool.name}
                  </Text>
                  <Line>{t(`tools.${tool.kind}`)}</Line>
                  {!tool.allowed && <Line>{t("tools.off")}</Line>}
                </Card>
              </li>
            ))}
          </ul>
        )}
      </Block>
      <Block title={t("model.title")}>
        <Line>
          {model.allowed_kinds.length > 0
            ? t("model.policy", {
                data: t(`data.${model.data_class}`),
                kinds: names(model.allowed_kinds),
              })
            : t("model.nowhere", { data: t(`data.${model.data_class}`) })}
        </Line>
        {model.kind === null ? (
          <Line>{t("model.yourChoice")}</Line>
        ) : (
          <>
            <Line>
              {model.name === null
                ? t("model.unnamed", { kind: t(`kind.${model.kind}`) })
                : t("model.named", {
                    name: model.name,
                    kind: t(`kind.${model.kind}`),
                  })}
            </Line>
            {model.data_classes.length > 0 && (
              <Line>
                {t("model.dataClasses", {
                  classes: model.data_classes
                    .map((name) => t(`data.${name}`))
                    .join(", "),
                })}
              </Line>
            )}
          </>
        )}
        {model.redacted_kinds.length > 0 && (
          <Line>
            {t("model.redacted", { kinds: names(model.redacted_kinds) })}
          </Line>
        )}
        {model.allowed === false && (
          <MessageCard
            variant="warning"
            title={t("model.blocked")}
            titleMaxLines={undefined}
          />
        )}
      </Block>
    </Section>
  );
}

function Quality({ about }: PartProps) {
  const t = useTranslations("agents.page.quality");
  const kinds = useTranslations("agents.page.access.kind");
  const format = useFormatter();
  const { pack } = about;
  return (
    <Section gap={8} alignItems="start" height="fit">
      <Block title={t("evaluation.title")}>
        {!pack || pack.evaluations.length === 0 ? (
          <Line>{t("evaluation.none")}</Line>
        ) : (
          <>
            <Line>
              {t("evaluation.pack", { pack: pack.id, version: pack.version })}
            </Line>
            <Lines
              lines={pack.evaluations.map((result) =>
                t(
                  result.passed ? "evaluation.passed" : "evaluation.failed",
                  {
                    passed: result.cases_passed,
                    total: result.cases_total,
                    model: result.model_name,
                    kind: kinds(result.route_kind),
                    date: format.dateTime(new Date(result.run_at), DATE),
                  }
                )
              )}
            />
          </>
        )}
      </Block>
      <Block title={t("test.title")}>
        <Line>
          {about.tested_at
            ? t("test.done", {
                date: format.dateTime(new Date(about.tested_at), DATE),
              })
            : t("test.none")}
        </Line>
      </Block>
    </Section>
  );
}

function Versions({ about }: PartProps) {
  const t = useTranslations("agents.page.versions");
  const format = useFormatter();
  if (about.versions.length === 0) return <Line>{t("none")}</Line>;
  return (
    <ol className="flex w-full flex-col gap-2 wrap-anywhere">
      {about.versions.map((version) => (
        <li key={version.version}>
          <Card border="solid" rounding={4} padding={4}>
            <Text as="p" font="main-ui-action" color="text-05">
              {t(version.status, { version: version.version })}
            </Text>
            <Text as="p" font="secondary-body" color="text-03">
              {t("published", {
                date: format.dateTime(new Date(version.published_at), DATE),
              })}
            </Text>
            <Line>{version.change_note ?? t("noNote")}</Line>
          </Card>
        </li>
      ))}
    </ol>
  );
}

const PARTS = {
  overview: Overview,
  access: Access,
  quality: Quality,
  versions: Versions,
} as const;
const TABS = ["overview", "access", "quality", "versions"] as const;

/** The same page for an agent that does not exist and one this person can't use. */
export function AgentUnavailable() {
  const t = useTranslations("agents.page.unavailable");
  const navigation = useNavigation();
  return (
    <SettingsLayouts.Root>
      <SettingsLayouts.Header title={t("title")} description={t("description")} />
      <SettingsLayouts.Body>
        <div>
          <Button prominence="secondary" {...navigation.linkTo("/app/agents")}>
            {t("back")}
          </Button>
        </div>
      </SettingsLayouts.Body>
    </SettingsLayouts.Root>
  );
}

/** One agent, for everyone who can use it: what it is for, what it can reach, how it was tested, and its versions. */
export default function AgentPage({ agentId }: { agentId: number | null }) {
  const t = useTranslations("agents.page");
  const card = useTranslations("agents.card");
  const copy = useTranslations("agents.modals.copyAgent");
  const navigation = useNavigation();
  const appPosition = useAppPosition();
  const [copying, setCopying] = useState(false);
  const { agent, error: agentError } = useAgent(agentId);
  const { about, error: aboutError } = useAgentAbout(agentId);
  const error = agentError ?? aboutError;
  const body = useRef<HTMLDivElement>(null);
  const loaded = !!agent && !!about;
  // The link that led here is gone, so the keyboard would start at the top of the page again.
  useEffect(() => {
    if (!loaded || !wasOpenedInApp() || document.activeElement !== document.body) return;
    body.current?.querySelector<HTMLElement>("[role='heading'][aria-level='1']")?.focus();
  }, [loaded]);
  // The same answer for an agent that does not exist and one this person can't use.
  const unavailable =
    agentId === null ||
    (error instanceof FetchError && [403, 404].includes(error.status));

  if (unavailable) return <AgentUnavailable />;

  const ready = agent && about ? { agent, about } : null;
  const actions = ready
    ? [
        ...(can(ready.agent, "edit")
          ? [
              <Button
                key="edit"
                icon={SvgEdit}
                prominence="secondary"
                {...navigation.linkTo(
                  `/app/agents/edit/${ready.agent.id}`
                )}
              >
                {t("edit")}
              </Button>,
            ]
          : []),
        ...(can(ready.agent, "copy")
          ? [
              <Button
                key="copy"
                icon={SvgCopy}
                prominence="secondary"
                onClick={() => setCopying(true)}
              >
                {copy("action.label")}
              </Button>,
            ]
          : []),
        ...(ready.about.needs_publishing
          ? []
          : [
              <Button
                key="chat"
                rightIcon={SvgBubbleText}
                onClick={() => appPosition.openAgent(ready.agent.id)}
              >
                {card("startChat.label")}
              </Button>,
            ]),
      ]
    : [];

  return (
    <div ref={body} className="contents">
    <SettingsLayouts.Root loading={!ready && !error} error={!ready && !!error}>
      <SettingsLayouts.Header
        icon={
          agent
            ? (props) => <AgentAvatar agent={agent} {...props} size={28} />
            : undefined
        }
        title={agent?.name ?? t("title")}
        description={agent?.description}
        actions={actions}
        stackActionsOnMobile
      />
      <SettingsLayouts.Body>
        {ready?.about.needs_publishing && (
          <MessageCard
            title={t("needsPublishing")}
            titleMaxLines={undefined}
          />
        )}
        {ready && (
          <Tabs defaultValue="overview" variant="pill" gap={6}>
            <Tabs.List>
              {TABS.map((name) => (
                <Tabs.Trigger key={name} value={name}>
                  {t(`tabs.${name}`)}
                </Tabs.Trigger>
              ))}
            </Tabs.List>
            {TABS.map((name) => {
              const Part = PARTS[name];
              return (
                <Tabs.Content key={name} value={name}>
                  <Part {...ready} />
                </Tabs.Content>
              );
            })}
          </Tabs>
        )}
      </SettingsLayouts.Body>
      {copying && agent && (
        <CopyAgentModal agent={agent} onClose={() => setCopying(false)} />
      )}
    </SettingsLayouts.Root>
    </div>
  );
}
