"use client";

import { useNavigation } from "@opal/navigation";
import { useState } from "react";
import { useTranslations } from "next-intl";
import { mutate } from "swr";
import { Button, Modal, Text } from "@opal/components";
import { Section, toast } from "@opal/layouts";
import { SvgCopy } from "@opal/icons";
import { copyAgent } from "@/lib/agents/svc";
import type { AgentCopyResult, MinimalAgent } from "@/lib/agents/types";
import { SWR_KEYS } from "@/lib/swr-keys";

const COUNTED = ["libraries", "folders", "documents", "files", "tools"] as const;

export interface CopyAgentModalProps {
  agent: Pick<MinimalAgent, "id" | "name">;
  onClose: () => void;
}

/** Says what a copy is, makes it, then says what the copy does not have. Render it only while it is open. */
export function CopyAgentModal({ agent, onClose }: CopyAgentModalProps) {
  const t = useTranslations("agents.modals.copyAgent");
  const navigation = useNavigation();
  const [copying, setCopying] = useState(false);
  const [copy, setCopy] = useState<AgentCopyResult | null>(null);

  async function makeCopy() {
    setCopying(true);
    try {
      setCopy(await copyAgent(agent.id, t("failed.message")));
      void mutate(SWR_KEYS.agents);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : t("failed.message"));
    } finally {
      setCopying(false);
    }
  }

  const leftOut = copy
    ? [
        ...COUNTED.filter((kind) => copy.left_out[kind] > 0).map((kind) =>
          t(`leftOut.${kind}`, { count: copy.left_out[kind] })
        ),
        ...(copy.left_out.model ? [t("leftOut.model")] : []),
      ]
    : [];

  return (
    <Modal open onOpenChange={(open) => !open && onClose()}>
      <Modal.Content width="sm" height="fit">
        <Modal.Header
          icon={SvgCopy}
          title={copy ? t("done.title") : t("confirm.title")}
          onClose={onClose}
        />
        <Modal.Body>
          {copy ? (
            // Replaces the question, so it is announced.
            <div role="status" className="w-full wrap-anywhere">
              <Section gap={3} alignItems="start" height="fit">
                <Text as="p" color="text-05">
                  {t("done.description", { name: copy.name })}
                </Text>
                {copy.needs_publishing && (
                  <Text as="p" color="text-05">
                    {t("done.needsPublishing")}
                  </Text>
                )}
                {leftOut.length > 0 && (
                  <div>
                    <Text as="p" font="main-ui-action" color="text-05">
                      {t("leftOut.title")}
                    </Text>
                    <ul className="list-disc ps-5">
                      {leftOut.map((line) => (
                        <li key={line}>
                          <Text color="text-04">{line}</Text>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </Section>
            </div>
          ) : (
            <div className="w-full wrap-anywhere">
              <Text as="p" color="text-05">
                {t("confirm.description", { name: agent.name })}
              </Text>
            </div>
          )}
        </Modal.Body>
        <Modal.Footer>
          <Button prominence="secondary" disabled={copying} onClick={onClose}>
            {copy ? t("done.close") : t("confirm.cancel")}
          </Button>
          {copy ? (
            <Button
              onClick={() => navigation.go(`/app/agents/edit/${copy.id}`)}
            >
              {t("done.open")}
            </Button>
          ) : (
            <Button disabled={copying} onClick={() => void makeCopy()}>
              {t("action.label")}
            </Button>
          )}
        </Modal.Footer>
      </Modal.Content>
    </Modal>
  );
}
