"use client";

import { useTranslations } from "next-intl";
import { Dropdown, SelectButton } from "@opal/components";
import { SvgCheckCircle, SvgSort, SvgTag } from "@opal/icons";
import {
  AGENT_QUALITIES,
  AGENT_SORTS,
  agentCategory,
  type AgentQuality,
  type AgentSort,
} from "@/lib/agents/catalogView";
import type { AgentLabel, MinimalAgent } from "@/lib/agents/types";

export function AgentCategoryFilter({
  categories,
  agents,
  value,
  onChange,
}: {
  categories: AgentLabel[];
  /** The agents every other filter lets through, to count by category. */
  agents: MinimalAgent[];
  value: number | null;
  onChange: (category: number | null) => void;
}) {
  const t = useTranslations("agents.filters.category");
  const selected = categories.find((category) => category.id === value);
  return (
    <Dropdown>
      <Dropdown.Trigger asChild>
        <SelectButton
          variant="select-filter"
          chevron
          labelFont="main-ui-action"
          icon={SvgTag}
          state={selected ? "selected" : "empty"}
          onClear={() => onChange(null)}
        >
          {selected?.name ?? t("all")}
        </SelectButton>
      </Dropdown.Trigger>
      <Dropdown.Data
        label={t("label")}
        value={selected ? String(selected.id) : "all"}
        items={[
          { kind: "option", value: "all", title: t("all") },
          ...categories.map((category) => ({
            kind: "option" as const,
            value: String(category.id),
            title: category.name,
            description: t("count", {
              count: agents.filter((a) => agentCategory(a)?.id === category.id)
                .length,
            }),
          })),
        ]}
        onSelect={({ value: next }) =>
          onChange(next === "all" ? null : Number(next))
        }
      />
    </Dropdown>
  );
}

export function AgentQualityFilter({
  value,
  onChange,
}: {
  value: AgentQuality[];
  onChange: (quality: AgentQuality[]) => void;
}) {
  const t = useTranslations("agents.filters.quality");
  const [first] = value;
  return (
    <Dropdown>
      <Dropdown.Trigger asChild>
        <SelectButton
          variant="select-filter"
          chevron
          labelFont="main-ui-action"
          icon={SvgCheckCircle}
          state={first ? "selected" : "empty"}
          onClear={() => onChange([])}
        >
          {!first
            ? t("all")
            : value.length === 1
              ? t(`${first}.title`)
              : t("both")}
        </SelectButton>
      </Dropdown.Trigger>
      <Dropdown.Data
        label={t("label")}
        values={new Set<string>(value)}
        items={AGENT_QUALITIES.map((quality) => ({
          kind: "option",
          value: quality,
          title: t(`${quality}.title`),
          description: t(`${quality}.description`),
        }))}
        onSelect={(option) =>
          onChange(
            AGENT_QUALITIES.filter(
              (quality) =>
                value.includes(quality) !== (quality === option.value)
            )
          )
        }
      />
    </Dropdown>
  );
}

export function AgentSortMenu({
  value,
  usageDays,
  onChange,
}: {
  value: AgentSort;
  usageDays: number;
  onChange: (sort: AgentSort) => void;
}) {
  const t = useTranslations("agents.filters.sort");
  return (
    <Dropdown>
      <Dropdown.Trigger asChild>
        <SelectButton
          variant="select-filter"
          chevron
          labelFont="main-ui-action"
          icon={SvgSort}
          state="empty"
        >
          {t("selected", { order: t(`${value}.title`) })}
        </SelectButton>
      </Dropdown.Trigger>
      <Dropdown.Data
        label={t("label")}
        value={value}
        items={AGENT_SORTS.map((sort) => ({
          kind: "option",
          value: sort,
          title: t(`${sort}.title`),
          description: t(`${sort}.description`, { days: usageDays }),
        }))}
        onSelect={(option) => {
          const sort = AGENT_SORTS.find((order) => order === option.value);
          if (sort) onChange(sort);
        }}
      />
    </Dropdown>
  );
}
