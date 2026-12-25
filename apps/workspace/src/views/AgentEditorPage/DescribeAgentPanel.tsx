"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useFormikContext } from "formik";
import { useTranslations } from "next-intl";
import { Button, Card, InputCheckbox, InputTextArea, InputTypeIn, Text } from "@opal/components";
import { Content, Section } from "@opal/layouts";
import { SvgSparkle } from "@opal/icons";
import {
  applyChanges,
  draftFromDescription,
  isBlocked,
  lineChanges,
  suggestedChanges,
  undoChanges,
  type AgentDraftProposal,
  type DescribedForm,
  type DraftTool,
  type SuggestedChange,
} from "@/lib/agents/describe";
import useKeepFocus from "@/hooks/useKeepFocus";
import type { AgentPilotKind } from "@/lib/agents/pilots";

const MAX_REQUEST = 4000;
const toolKeys = {
  web_search: "editor.actions.webSearch.title",
  open_url: "editor.actions.openUrl.title",
  code_interpreter: "editor.actions.codeInterpreter.title",
  image_generation: "editor.actions.imageGeneration.title",
} as const satisfies Record<DraftTool, string>;

/**
 * Fills in the form from a description, or changes it as asked. The answer is shown as changes to pick from: the form
 * changes when the person applies them, and nothing is saved before they save the form.
 */
export default function DescribeAgentPanel({ mayChooseTemplate }: { mayChooseTemplate: boolean }) {
  const t = useTranslations("agents");
  const id = useId();
  const { values, setValues } = useFormikContext<DescribedForm>();
  const [request, setRequest] = useState("");
  const [questions, setQuestions] = useState<{ question: string; answer: string }[]>([]);
  const [proposal, setProposal] = useState<AgentDraftProposal | null>(null);
  // Whether the suggestions are for a new job, or a change that the person asked for.
  const [fresh, setFresh] = useState(false);
  const [switched, setSwitched] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(null);
  const [applied, setApplied] = useState<{ before: DescribedForm; fields: Partial<DescribedForm> } | null>(null);
  const running = useRef<AbortController | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  useEffect(() => () => running.current?.abort(), []);
  const panel = useRef<HTMLDivElement>(null);
  useKeepFocus(panel);

  const changing = values.instructions.trim() !== "";
  const changes = proposal ? suggestedChanges(proposal, values) : [];
  // Ticked until the person unticks it, except what makes a different kind of agent or lets it do more: small models
  // suggest those too often.
  const isOptional = (change: SuggestedChange) =>
    change.id === "template" ||
    ("tool" in change && fresh) ||
    // Also after a request for a change: asked for a library that is not there, a model may offer another one.
    ("library" in change && change.add && !change.library.related);
  const isOn = (change: SuggestedChange) => switched.includes(change.id) === isOptional(change);
  const ticked = changes.filter(isOn);
  const chosen = ticked.filter((change) => !isBlocked(change, ticked));
  const templateName = (kind: AgentPilotKind) => t(`describe.template.${kind}`);

  async function send(answers: { question: string; answer: string }[] | null) {
    const controller = new AbortController();
    running.current = controller;
    setBusy(true);
    setMessage(null);
    setProposal(null);
    setSwitched([]);
    setFresh(!changing);
    try {
      const answer = await draftFromDescription(request.trim(), values, {
        mayChooseTemplate,
        answers,
        signal: controller.signal,
        fallback: t("describe.failed"),
      });
      if (controller.signal.aborted) return;
      if (answer.questions.length) {
        setQuestions(answer.questions.map((question) => ({ question, answer: "" })));
        return;
      }
      setQuestions([]);
      setProposal(answer);
    } catch (error) {
      if (controller.signal.aborted) return;
      setMessage({ text: error instanceof Error ? error.message : t("describe.failed"), error: true });
    } finally {
      if (running.current === controller) {
        running.current = null;
        setBusy(false);
      }
    }
  }

  function stop() {
    running.current?.abort();
    running.current = null;
    setBusy(false);
    setMessage({ text: t("describe.stopped") });
  }

  function apply() {
    const fields = applyChanges(values, chosen);
    void setValues({ ...values, ...fields });
    setApplied({ before: values, fields });
    setProposal(null);
    setRequest("");
    setMessage({ text: t("describe.applied") });
    input.current?.focus();
  }

  function discard() {
    setProposal(null);
    input.current?.focus();
  }

  function undo() {
    if (!applied) return;
    const { restore, kept } = undoChanges(values, applied.before, applied.fields);
    void setValues({ ...values, ...restore });
    setApplied(null);
    setMessage({ text: kept ? t("describe.undoneExcept", { count: kept }) : t("describe.undone") });
  }

  function heading(change: SuggestedChange): string {
    if ("library" in change) return t(change.add ? "describe.addLibrary" : "describe.removeLibrary", { name: change.library.name });
    if ("tool" in change) return t(change.add ? "describe.addTool" : "describe.removeTool", { name: t(toolKeys[change.tool]) });
    if (change.id === "template") return t("describe.useTemplate", { name: templateName(change.template) });
    return t(`describe.field.${change.id}`);
  }

  const empty = (field: "document_set_ids") => !values.enable_knowledge || values[field].length === 0;
  const noLibrary = fresh && empty("document_set_ids") && !changes.some((change) => "library" in change);

  return (
    <div ref={panel} className="w-full">
    <Card border="solid" rounding={4}>
      <Section gap={3} alignItems="stretch" height="fit">
        <Content
          icon={SvgSparkle}
          font="main-ui-action"
          title={t(changing ? "describe.changeTitle" : "describe.title")}
          description={t(changing ? "describe.changeHelp" : "describe.help")}
        />
        <InputTextArea
          ref={input}
          data-focus-home=""
          aria-label={t(changing ? "describe.changeTitle" : "describe.title")}
          placeholder={t(changing ? "describe.changePlaceholder" : "describe.placeholder")}
          rows={3}
          autoResize
          maxRows={12}
          maxLength={MAX_REQUEST}
          variant={busy ? "readOnly" : undefined}
          value={request}
          onChange={(event) => {
            setRequest(event.target.value);
            setQuestions([]);
          }}
        />
        {questions.length > 0 && !busy && (
          <Section gap={2} alignItems="stretch" height="fit">
            <div tabIndex={-1} data-focus-first="">
              <Text as="p" color="text-04" role="status">{t("describe.questions")}</Text>
            </div>
            {questions.map(({ question, answer }, index) => (
              <label key={question} className="block w-full space-y-1">
                <Text as="span" color="text-05">{question}</Text>
                <InputTypeIn
                  aria-label={question}
                  maxLength={1000}
                  value={answer}
                  onChange={(event) =>
                    setQuestions(questions.map((q, i) => (i === index ? { ...q, answer: event.target.value } : q)))
                  }
                  // This is inside the agent's own form, which Enter would save.
                  onKeyDown={(event) => event.key === "Enter" && event.preventDefault()}
                />
              </label>
            ))}
          </Section>
        )}
        <Section flexDirection="row" justifyContent="start" height="fit" gap={2} wrap>
          {busy ? (
            <>
              <div tabIndex={-1} data-focus-first="">
                <Text as="p" color="text-03" role="status">{t("describe.working")}</Text>
              </div>
              <Button type="button" prominence="secondary" onClick={stop}>{t("describe.stop")}</Button>
            </>
          ) : questions.length > 0 ? (
            <>
              <Button type="button" disabled={!questions.some((q) => q.answer.trim())} onClick={() => void send(questions)}>
                {t("describe.answer")}
              </Button>
              <Button type="button" prominence="secondary" onClick={() => void send([])}>{t("describe.skip")}</Button>
            </>
          ) : (
            <Button
              type="button"
              prominence={proposal ? "secondary" : "primary"}
              disabled={!request.trim()}
              onClick={() => void send(null)}
            >
              {t(proposal ? "describe.again" : changing ? "describe.suggest" : "describe.fill")}
            </Button>
          )}
        </Section>
        {(message || (applied && !busy)) && (
          <Section flexDirection="row" justifyContent="start" height="fit" gap={2} wrap>
            {message && (
              <Text as="p" color={message.error ? "text-05" : "text-03"} role={message.error ? "alert" : "status"}>
                {message.text}
              </Text>
            )}
            {applied && !busy && (
              <Button type="button" prominence="secondary" onClick={undo}>{t("describe.undo")}</Button>
            )}
          </Section>
        )}
        {proposal && (
          <section aria-labelledby={`${id}-changes`} className="w-full">
            <Section gap={3} alignItems="stretch" height="fit">
              <div id={`${id}-changes`} role="heading" aria-level={3} tabIndex={-1} data-focus-first="" ref={(node) => node?.scrollIntoView?.({ block: "nearest" })}>
                <Text font="main-ui-action" color="text-05" role="status">
                  {changes.length ? t("describe.changes", { count: changes.length }) : t("describe.noChanges")}
                </Text>
              </div>
              {changes.length > 0 && (
                <ul className="w-full list-none space-y-3">
                  {changes.map((change) => {
                    const blocked = isBlocked(change, ticked);
                    return (
                      <li key={change.id} className="flex items-start gap-2">
                        <InputCheckbox
                          aria-label={heading(change)}
                          disabled={blocked}
                          checked={isOn(change) && !blocked}
                          onCheckedChange={() =>
                            setSwitched(
                              switched.includes(change.id) ? switched.filter((c) => c !== change.id) : [...switched, change.id]
                            )
                          }
                        />
                        <div className="min-w-0 flex-1 space-y-1 wrap-anywhere">
                          <Text as="p" color="text-05">{heading(change)}</Text>
                          <Details change={change} blocked={blocked} />
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
              {changes.some((change) => isOptional(change) && !isOn(change)) && (
                <Text as="p" color="text-03">{t("describe.optional")}</Text>
              )}
              {noLibrary && <Text as="p" color="text-03">{t("describe.noLibrary")}</Text>}
              <Text as="p" color="text-03">{t("describe.never")}</Text>
              <Section flexDirection="row" justifyContent="start" height="fit" gap={2} wrap>
                {changes.length > 0 && (
                  <Button type="button" disabled={!chosen.length} onClick={apply}>
                    {t("describe.apply", { count: chosen.length })}
                  </Button>
                )}
                <Button type="button" prominence="secondary" onClick={discard}>{t("describe.discard")}</Button>
              </Section>
            </Section>
          </section>
        )}
      </Section>
    </Card>
    </div>
  );
}

/** What a change does: the reason the model gave, or the lines that go and come. */
function Details({ change, blocked }: { change: SuggestedChange; blocked: boolean }) {
  const t = useTranslations("agents");
  if (blocked) return <Text as="p" color="text-03">{t("describe.notWithTemplate")}</Text>;
  if (change.id === "template") return <Text as="p" color="text-03">{t(`modals.viewer.pilotGuide.${change.template}.output`)}</Text>;
  if ("library" in change || "tool" in change) {
    const why = "library" in change ? change.library.why : change.why;
    return why ? <Text as="p" color="text-03">{t("describe.why", { reason: why })}</Text> : null;
  }
  const { removed, added } = lineChanges(change.before, change.after);
  return (
    <>
      {([["removed", removed], ["added", added]] as const).map(([kind, lines]) =>
        lines.length ? (
          <div key={kind} className="border-s-2 border-border-02 ps-2">
            {change.before && <Text as="p" color="text-03" font="secondary-body">{t(`describe.${kind}`)}</Text>}
            {lines.map((line, index) =>
              kind === "removed" ? (
                <del key={index} className="block text-sm text-text-03">{line}</del>
              ) : (
                <p key={index} className="text-sm text-text-05">{line}</p>
              )
            )}
          </div>
        ) : null
      )}
    </>
  );
}
