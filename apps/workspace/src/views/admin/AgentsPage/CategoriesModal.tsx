"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { mutate } from "swr";
import { Button, InputTypeIn, Modal, Text } from "@opal/components";
import { Section, toast } from "@opal/layouts";
import { SvgEdit, SvgPlus, SvgTag, SvgTrash } from "@opal/icons";
import { useFocusOnMount } from "@opal/hooks";
import { parseErrorDetail } from "@/lib/fetcher";
import { useAgentLabels } from "@/lib/agents/hooks";
import type { AgentLabel } from "@/lib/agents/types";
import { SWR_KEYS } from "@/lib/swr-keys";

const MAX_NAME_LENGTH = 60;

type Step =
  | { kind: "rename"; id: number; name: string }
  | { kind: "delete"; id: number };

/** Where administrators keep the catalog's categories. Render it only while it is open. */
export function CategoriesModal({ onClose }: { onClose: () => void }) {
  const t = useTranslations("admin.agents.categories");
  const { labels, error, createCategory, updateLabel, deleteLabel } =
    useAgentLabels();
  const [newName, setNewName] = useState("");
  const [step, setStep] = useState<Step | null>(null);
  const [saving, setSaving] = useState(false);
  const focusOnMount = useFocusOnMount<HTMLInputElement>();
  const categories = (labels ?? [])
    .filter((label) => label.is_category)
    .sort((a, b) => a.name.localeCompare(b.name));

  async function save(
    action: () => Promise<void | Response>,
    done: () => void,
  ) {
    setSaving(true);
    try {
      const response = await action();
      if (response && !response.ok) {
        throw new Error(await parseErrorDetail(response, t("failed")));
      }
      done();
      // The cards carry the names.
      void mutate(SWR_KEYS.agents);
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : t("failed"));
    } finally {
      setSaving(false);
    }
  }

  function add(event: React.FormEvent) {
    event.preventDefault();
    const name = newName.trim();
    if (name && !saving)
      void save(
        () => createCategory(name),
        () => setNewName(""),
      );
  }

  function rename(event: React.FormEvent, id: number, typed: string) {
    event.preventDefault();
    const name = typed.trim();
    if (name && !saving)
      void save(
        () => updateLabel(id, name),
        () => setStep(null),
      );
  }

  function row(category: AgentLabel) {
    if (step?.id === category.id && step.kind === "rename") {
      return (
        <form className="w-full" onSubmit={(event) => rename(event, step.id, step.name)}>
          <Section flexDirection="row" justifyContent="start" height="fit" gap={2} wrap>
            <div className="min-w-0 flex-1 basis-48">
              <InputTypeIn
                ref={focusOnMount}
                aria-label={t("rename.input", { name: category.name })}
                maxLength={MAX_NAME_LENGTH}
                value={step.name}
                onChange={(event) => setStep({ ...step, name: event.target.value })}
              />
            </div>
            <Button prominence="secondary" type="button" onClick={() => setStep(null)}>
              {t("cancel")}
            </Button>
            <Button type="submit" disabled={saving || !step.name.trim()}>
              {t("rename.save")}
            </Button>
          </Section>
        </form>
      );
    }
    if (step?.id === category.id) {
      return (
        <div role="alert" className="w-full">
          <Section flexDirection="row" justifyContent="start" height="fit" gap={2} wrap>
            <div className="min-w-0 flex-1 basis-48 wrap-anywhere">
              <Text as="p" color="text-05">
                {t("delete.question", { name: category.name })}
              </Text>
            </div>
            <Button prominence="secondary" onClick={() => setStep(null)}>
              {t("cancel")}
            </Button>
            <Button
              variant="danger"
              disabled={saving}
              onClick={() => void save(() => deleteLabel(category.id), () => setStep(null))}
            >
              {t("delete.confirm")}
            </Button>
          </Section>
        </div>
      );
    }
    return (
      <Section flexDirection="row" height="fit" gap={1}>
        <div className="min-w-0 flex-1 wrap-anywhere">
          <Text as="p" color="text-05">
            {category.name}
          </Text>
        </div>
        <Button
          icon={SvgEdit}
          prominence="tertiary"
          tooltip={t("rename.action", { name: category.name })}
          onClick={() => setStep({ kind: "rename", id: category.id, name: category.name })}
        />
        <Button
          icon={SvgTrash}
          prominence="tertiary"
          tooltip={t("delete.action", { name: category.name })}
          onClick={() => setStep({ kind: "delete", id: category.id })}
        />
      </Section>
    );
  }

  return (
    <Modal open onOpenChange={(open) => !open && onClose()}>
      <Modal.Content width="sm" height="fit">
        <Modal.Header icon={SvgTag} title={t("title")} description={t("description")} onClose={onClose} />
        <Modal.Body>
          <Section gap={3} alignItems="stretch" height="fit">
            <form className="w-full" onSubmit={add}>
              <Section flexDirection="row" height="fit" gap={2}>
                <div className="min-w-0 flex-1">
                  <InputTypeIn
                    aria-label={t("add.input")}
                    placeholder={t("add.input")}
                    maxLength={MAX_NAME_LENGTH}
                    value={newName}
                    onChange={(event) => setNewName(event.target.value)}
                  />
                </div>
                <Button type="submit" icon={SvgPlus} disabled={saving || !newName.trim()}>
                  {t("add.action")}
                </Button>
              </Section>
            </form>
            {error || (labels && categories.length === 0) ? (
              <Text as="p" color="text-03">
                {error ? t("loadFailed") : t("empty")}
              </Text>
            ) : (
              <ul className="w-full space-y-1">
                {categories.map((category) => (
                  <li key={category.id}>{row(category)}</li>
                ))}
              </ul>
            )}
          </Section>
        </Modal.Body>
      </Modal.Content>
    </Modal>
  );
}
