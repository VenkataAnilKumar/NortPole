"use client";

import { ResponsiveLayout } from "@opal/layouts";
import { ActionButton, NativeInput } from "@opal/components";
import { SvgAlertTriangle, SvgCheck, SvgCircle, SvgX } from "@opal/icons";
import { useTranslations } from "next-intl";
import { useId, useState } from "react";

type Result = "supported" | "not_supported" | "contradicted" | "not_checked";

/** What the claim checker found for one sentence that cites a source. */
export interface ClaimResult {
  result: Result;
  reason: string | null;
  source: number | null;
  quote: string | null;
  figures: string[];
}

/** How the check of the whole draft went. */
export interface DraftCheck {
  conflicts: { a: number; quote_a: string; b: number; quote_b: string }[];
  compared: "yes" | "no" | "one_source";
  corrections: number[];
  model: string | null;
  route: string | null;
  at: string | null;
  error: string | null;
}

interface CheckedClaim {
  i: number;
  text: string;
  cites: number[];
  status: string;
  decision: "keep" | "remove" | null;
  reason?: string | null;
  check?: ClaimResult;
}

const LABEL = {
  supported: { icon: SvgCheck, text: "checkSourceSaysThis", tone: "text-text-03" },
  not_supported: { icon: SvgAlertTriangle, text: "checkNotFoundInSource", tone: "text-status-text-warning-05" },
  contradicted: { icon: SvgX, text: "checkSourceSaysOtherwise", tone: "text-status-text-error-05" },
  not_checked: { icon: SvgCircle, text: "checkNotChecked", tone: "text-text-03" },
} as const;

const small = "min-h-9 rounded-lg border border-border-02 px-3 text-xs font-semibold text-text-05 disabled:opacity-50";

export const isFlagged = (check?: ClaimResult) => check?.result === "not_supported" || check?.result === "contradicted";

/** The result beside a sentence: a word and an icon, the words of the source, and what the owner can do about it. */
export function ClaimCheck({
  claim,
  canDecide,
  busy,
  onDecide,
}: {
  claim: CheckedClaim;
  canDecide: boolean;
  busy: boolean;
  onDecide: (decision: "keep" | "remove", reason: string) => void;
}) {
  const t = useTranslations("workspaceUi");
  const [reason, setReason] = useState("");
  const reasonId = useId();
  const check = claim.check;
  if (!check) return null;
  const { icon: Icon, text, tone } = LABEL[check.result];

  return (
    <div className="mt-1 text-xs" data-testid="claim-check" data-result={check.result}>
      <p className={`flex items-center gap-1 font-medium ${tone}`}>
        <Icon className="h-3.5 w-3.5 shrink-0 stroke-current" aria-hidden />
        <span>{t(text)}</span>
      </p>
      {check.quote && (
        <p className="mt-0.5 break-words text-text-03">
          “{check.quote}” [{check.source}]
        </p>
      )}
      {check.figures.length > 0 && (
        <p className="mt-0.5 text-text-03">{t("checkFiguresNotInSource", { figures: check.figures.join(", ") })}</p>
      )}
      {check.reason === "no_quote" && <p className="mt-0.5 text-text-03">{t("checkNoQuote")}</p>}
      {check.reason === "too_long" && <p className="mt-0.5 text-text-03">{t("checkTooLong")}</p>}
      {claim.decision === "remove" && <p className="mt-0.5 text-text-03">{t("checkRemoved")}</p>}
      {claim.decision === "keep" && claim.reason && (
        <p className="mt-0.5 break-words text-text-03">{t("checkKeptBecause", { reason: claim.reason })}</p>
      )}
      {canDecide && check.result !== "supported" && claim.decision === null && (
        <ResponsiveLayout display="flex" className="mt-2 flex-wrap items-end gap-2">
          <label htmlFor={reasonId} className="flex min-w-0 flex-1 basis-48 flex-col gap-1 text-text-03">
            {t("checkReasonToKeep")}
            <NativeInput
              id={reasonId}
              className="min-h-9 w-full rounded-lg border border-border-02 bg-background-neutral-00 px-2 text-xs text-text-05"
              value={reason}
              maxLength={300}
              onChange={(e) => setReason(e.target.value)}
            />
          </label>
          <ActionButton type="button" className={small} disabled={busy || !reason.trim()} onClick={() => onDecide("keep", reason)}>
            {t("keep")}
          </ActionButton>
          <ActionButton type="button" className={small} disabled={busy} onClick={() => onDecide("remove", "")}>
            {t("remove")}
          </ActionButton>
        </ResponsiveLayout>
      )}
    </div>
  );
}

/** Sources that call themselves a correction, and sources that disagree. Shown above the draft: a sentence taken from a false source matches that source. */
export function SourceWarnings({ check, claims }: { check: DraftCheck | null; claims: CheckedClaim[] | null }) {
  const t = useTranslations("workspaceUi");
  if (!check) return null;
  const corrections = check.corrections.filter((n) => (claims ?? []).some((c) => c.decision !== "remove" && c.cites.includes(n)));
  return (
    <>
      {corrections.length > 0 && (
        <p className="mb-3 flex gap-1 rounded-xl border border-status-warning-02 px-3 py-2 text-sm text-text-05" data-testid="source-corrections">
          <SvgAlertTriangle className="mt-0.5 h-4 w-4 shrink-0 stroke-current" aria-hidden />
          <span>{t("checkDraftReliesOnCorrection", { sources: corrections.map((n) => `[${n}]`).join(", ") })}</span>
        </p>
      )}
      {check.conflicts.length > 0 && <Conflicts check={check} claims={claims} />}
    </>
  );
}

function Conflicts({ check, claims }: { check: DraftCheck; claims: CheckedClaim[] | null }) {
  const t = useTranslations("workspaceUi");
  return (
    <section
      className="mb-3 rounded-xl border border-status-warning-02 px-3 py-2 text-sm text-text-05"
      aria-labelledby="conflicts-h"
      data-testid="source-conflicts"
    >
      <h4 id="conflicts-h" className="flex items-center gap-1 font-semibold">
        <SvgAlertTriangle className="h-4 w-4 shrink-0 stroke-current" aria-hidden />
        {t("checkSourcesDisagree")}
      </h4>
      <p className="mt-1 text-xs text-text-03">{t("checkSourcesDisagreeHelp")}</p>
      <ul className="mt-2 space-y-3">
        {check.conflicts.map((c, k) => {
          const using = (claims ?? []).filter((x) => x.decision !== "remove" && (x.cites.includes(c.a) || x.cites.includes(c.b)));
          return (
            <li key={k}>
              <div className="break-words">[{c.a}] “{c.quote_a}”</div>
              <div className="mt-1 break-words">[{c.b}] “{c.quote_b}”</div>
              {using.length > 0 && (
                <details className="mt-1 text-xs text-text-03">
                  <summary className="cursor-pointer">{t("checkSentencesUsingThem", { count: using.length })}</summary>
                  <ul className="mt-1 list-disc space-y-1 pl-5">
                    {using.map((x) => (
                      <li key={x.i} className="break-words">{x.text}</li>
                    ))}
                  </ul>
                </details>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** What the check covers, what went wrong, and checking what is still missing. */
export function CheckFooter({
  check,
  claims,
  sources,
  canCheck,
  busy,
  onCheck,
}: {
  check: DraftCheck | null;
  claims: CheckedClaim[] | null;
  sources: number;
  canCheck: boolean;
  busy: boolean;
  onCheck: () => void;
}) {
  const t = useTranslations("workspaceUi");
  const cited = (claims ?? []).filter((c) => c.check && c.decision === null);
  if (cited.length === 0) return null;
  const open = cited.filter((c) => c.check?.result === "not_checked").length;
  const notCompared = sources > 1 && check?.compared !== "yes";
  return (
    <div className="mt-3 text-xs text-text-03" data-testid="check-footer">
      {check?.error && <p role="alert" className="mb-1 text-status-text-warning-05">{check.error}</p>}
      <p>{t("checkCanBeWrong")}</p>
      {check && notCompared && <p className="mt-1">{t("checkSourcesNotCompared")}</p>}
      {canCheck && (open > 0 || notCompared) && (
        <ActionButton type="button" className={`${small} mt-2 min-h-11`} disabled={busy} onClick={onCheck}>
          {t(open > 0 ? "checkOpenSentences" : "checkCompareSources", { count: open })}
        </ActionButton>
      )}
    </div>
  );
}
