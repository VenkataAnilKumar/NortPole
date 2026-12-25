"use client";

import { ResponsiveLayout } from "@opal/layouts";
import { ActionButton, NativeInput } from "@opal/components";
import { useTranslations } from "next-intl";
import { useState } from "react";

/** One version of the draft. A repair also stores what it changed; an empty `after` was removed. */
export interface DraftVersion {
  v: number;
  by: "model" | "owner" | "repair" | "restored";
  text: string;
  at: string;
  changes?: { before: string; after: string }[];
  asked?: boolean;
  restored?: number;
}

/** The owner's last request to rewrite sentences, and how it ended. */
export interface RepairRequest {
  status: "waiting" | "done" | "failed" | "stopped";
  same?: number;
  message?: string;
}

const button = "min-h-11 rounded-xl border border-border-02 px-4 text-sm font-semibold text-text-05 disabled:opacity-50";

/** Who made a version, for the history. */
export const VERSION_BY = {
  model: "versionByModel",
  owner: "versionByOwner",
  repair: "versionByRepair",
  restored: "versionByRestore",
} as const;

/** Below the draft while sentences are being chosen: a wish in the owner's words, and sending them back. */
export function RepairBar({
  count,
  max,
  busy,
  again,
  onSend,
  onCancel,
}: {
  count: number;
  max: number;
  busy: boolean;
  /** The text changed while sentences were being chosen. */
  again: boolean;
  onSend: (note: string) => void;
  onCancel: () => void;
}) {
  const t = useTranslations("workspaceUi");
  const [note, setNote] = useState("");
  return (
    <section className="mt-3 rounded-xl border border-border-01 px-3 py-3" aria-labelledby="repair-h" data-testid="repair-bar">
      <h4 id="repair-h" className="text-sm font-semibold text-text-05">{t("repairChoose")}</h4>
      <p className="mt-1 text-xs text-text-03">{t("repairHelp")}</p>
      <label className="mt-2 flex flex-col gap-1 text-xs text-text-03">
        {t("repairNote")}
        <NativeInput
          className="min-h-11 w-full rounded-xl border border-border-02 bg-background-neutral-00 px-3 text-sm text-text-05"
          value={note}
          maxLength={500}
          onChange={(e) => setNote(e.target.value)}
        />
      </label>
      {again && count === 0 && <p role="alert" className="mt-2 text-xs text-status-text-warning-05">{t("repairChooseAgain")}</p>}
      {count > max && <p role="alert" className="mt-2 text-xs text-status-text-warning-05">{t("repairTooMany", { max })}</p>}
      <ResponsiveLayout display="flex" className="mt-3 flex-wrap gap-2">
        <ActionButton type="button" className={button} disabled={busy || count === 0 || count > max} onClick={() => onSend(note)}>
          {t("repairSend", { count })}
        </ActionButton>
        <ActionButton type="button" className={button} disabled={busy} onClick={onCancel}>{t("cancel")}</ActionButton>
      </ResponsiveLayout>
    </section>
  );
}

/** Each changed sentence, before and after. */
export function Changes({ changes }: { changes: { before: string; after: string }[] }) {
  const t = useTranslations("workspaceUi");
  return (
    <ul className="mt-2 space-y-2" data-testid="repair-changes">
      {changes.map((c, k) => (
        <li key={k} className="grid gap-2 rounded-lg border border-border-01 px-3 py-2 text-sm sm:grid-cols-2">
          <div className="min-w-0 break-words text-text-03">
            <div className="text-xs font-semibold">{t("repairBefore")}</div>
            {c.before}
          </div>
          <div className="min-w-0 break-words text-text-05">
            <div className="text-xs font-semibold">{t("repairAfter")}</div>
            {c.after || <em>{t("repairRemoved")}</em>}
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Above the draft: how the last request ended, and what the current version changed. */
export function RepairResult({
  request,
  versions,
  canRestore,
  busy,
  onRestore,
}: {
  request: RepairRequest | null | undefined;
  versions: DraftVersion[] | null;
  canRestore: boolean;
  busy: boolean;
  onRestore: (version: number) => void;
}) {
  const t = useTranslations("workspaceUi");
  const last = versions?.at(-1);
  const before = versions?.at(-2);
  const changes = last?.by === "repair" ? (last.changes ?? []) : [];
  const same = request?.status === "done" ? (request.same ?? 0) : 0;
  if (changes.length === 0 && same === 0 && request?.status !== "failed" && request?.status !== "stopped") return null;
  return (
    <section className="mb-3 rounded-xl border border-border-01 px-3 py-2 text-sm text-text-05" aria-live="polite" data-testid="repair-result">
      {request?.status === "failed" && <p role="alert" className="text-status-text-warning-05">{request.message}</p>}
      {request?.status === "stopped" && <p>{t("repairStopped")}</p>}
      {same > 0 && <p className="mb-2 text-status-text-warning-05">{t("repairSame", { count: same })}</p>}
      {changes.length > 0 && (
        <>
          <h4 className="font-semibold">{t("repairChanged", { count: changes.length })}</h4>
          <p className="mt-1 text-xs text-text-03">{t(last?.asked ? "repairChangedHelp" : "repairAutomaticHelp")}</p>
          <Changes changes={changes} />
          {canRestore && before && (
            <ActionButton type="button" className={`${button} mt-3`} disabled={busy} onClick={() => onRestore(before.v)}>
              {t("versionRestore", { version: before.v })}
            </ActionButton>
          )}
        </>
      )}
    </section>
  );
}
