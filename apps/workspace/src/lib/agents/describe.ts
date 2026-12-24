import isEqual from "lodash/isEqual";
import { AGENT_PILOTS, type AgentPilotKind } from "@/lib/agents/pilots";
import { parseErrorDetail } from "@/lib/agents/svc";

export const DRAFT_TOOLS = ["web_search", "open_url", "code_interpreter", "image_generation"] as const;
export type DraftTool = (typeof DRAFT_TOOLS)[number];

/** The part of the agent form that a description can fill in. */
export interface DescribedForm extends Record<DraftTool, boolean> {
  name: string;
  description: string;
  instructions: string;
  starter_messages: string[];
  pilot: AgentPilotKind | null;
  enable_knowledge: boolean;
  document_set_ids: number[];
  document_ids: string[];
  hierarchy_node_ids: number[];
  user_file_ids: string[];
}

interface SuggestedLibrary {
  id: number;
  name: string;
  why: string;
  /** It shares a word with the request, so not only the model says that it fits. */
  related: boolean;
}

/** Only what would change; mirrors AgentDraftProposal on the server. */
export interface AgentDraftProposal {
  questions: string[];
  name: string | null;
  description: string | null;
  instructions: string | null;
  starters: string[] | null;
  template: AgentPilotKind | null;
  add_libraries: SuggestedLibrary[];
  remove_libraries: SuggestedLibrary[];
  add_tools: { name: DraftTool; why: string }[];
  remove_tools: DraftTool[];
}

export type SuggestedChange =
  | { id: "name" | "description" | "instructions"; before: string; after: string }
  | { id: "starters"; before: string; after: string; list: string[] }
  | { id: "template"; template: AgentPilotKind }
  | { id: `library:${number}`; library: SuggestedLibrary; add: boolean }
  | { id: `tool:${DraftTool}`; tool: DraftTool; why: string; add: boolean };

const filled = (messages: string[]) => messages.map((m) => m.trim()).filter(Boolean);

/** Libraries stay in the form while Knowledge is off, but the agent does not use them. */
const libraries = (form: DescribedForm) => (form.enable_knowledge ? form.document_set_ids : []);

/** What the suggestions would change in the form as it is now. Nothing here can share, publish or pick a model. */
export function suggestedChanges(proposal: AgentDraftProposal, form: DescribedForm): SuggestedChange[] {
  const changes: SuggestedChange[] = [];
  for (const id of ["name", "description", "instructions"] as const) {
    const after = proposal[id];
    if (after && after !== form[id].trim()) changes.push({ id, before: form[id].trim(), after });
  }
  if (proposal.starters && !isEqual(proposal.starters, filled(form.starter_messages))) {
    changes.push({
      id: "starters",
      before: filled(form.starter_messages).join("\n"),
      after: proposal.starters.join("\n"),
      list: proposal.starters,
    });
  }
  if (proposal.template && proposal.template !== form.pilot) changes.push({ id: "template", template: proposal.template });
  const used = libraries(form);
  for (const library of proposal.add_libraries)
    if (!used.includes(library.id)) changes.push({ id: `library:${library.id}`, library, add: true });
  for (const library of proposal.remove_libraries)
    if (used.includes(library.id)) changes.push({ id: `library:${library.id}`, library, add: false });
  for (const { name, why } of proposal.add_tools)
    if (!form[name]) changes.push({ id: `tool:${name}`, tool: name, why, add: true });
  for (const name of proposal.remove_tools)
    if (form[name]) changes.push({ id: `tool:${name}`, tool: name, why: "", add: false });
  return changes;
}

/** A guided agent has no actions, and one that reads an upload uses no Knowledge. */
export function isBlocked(change: SuggestedChange, chosen: SuggestedChange[]): boolean {
  const template = chosen.find((other) => other.id === "template");
  if (template?.id !== "template") return false;
  return ("tool" in change && change.add) || ("library" in change && change.add && !AGENT_PILOTS[template.template].requiresKnowledge);
}

/** The form fields that the chosen changes set. */
export function applyChanges(form: DescribedForm, chosen: SuggestedChange[]): Partial<DescribedForm> {
  const next: Partial<DescribedForm> = {};
  const template = chosen.flatMap((change) => (change.id === "template" ? [change.template] : []))[0];
  let used = libraries(form);
  let knowledge = form.enable_knowledge;
  for (const change of chosen) {
    if (isBlocked(change, chosen)) continue;
    if ("library" in change) {
      used = change.add ? [...used, change.library.id] : used.filter((id) => id !== change.library.id);
    } else if ("tool" in change) {
      next[change.tool] = change.add;
    } else if (change.id === "starters") {
      next.starter_messages = form.starter_messages.map((_, i) => change.list[i] ?? "");
    } else if (change.id !== "template") {
      next[change.id] = change.after;
    }
  }
  if (template) {
    next.pilot = template;
    // The tested instructions come first, and the described ones add to them.
    const own = (next.instructions ?? form.instructions).trim();
    const tested = AGENT_PILOTS[template].instructions;
    next.instructions = own && !own.includes(tested) ? `${tested}\n\n${own}` : own || tested;
    knowledge = AGENT_PILOTS[template].requiresKnowledge;
  }
  if (!isEqual(used, libraries(form))) {
    const added = used.some((id) => !libraries(form).includes(id));
    const others = form.document_ids.length + form.hierarchy_node_ids.length + form.user_file_ids.length;
    // Knowledge that is on without any choice reads everything the person can open. Removing the last library must not
    // do that.
    if (!template) knowledge = added || used.length > 0 || others > 0;
    next.document_set_ids = used;
  }
  if (knowledge !== form.enable_knowledge) {
    next.enable_knowledge = knowledge;
    // What was left over from before Knowledge was turned off does not come back with it.
    if (knowledge) Object.assign(next, { document_set_ids: used, document_ids: [], hierarchy_node_ids: [], user_file_ids: [] });
  }
  return next;
}

const KNOWLEDGE = ["enable_knowledge", "document_set_ids", "document_ids", "hierarchy_node_ids", "user_file_ids"] as const;

/** Takes back what was applied, except where the person has changed it since. */
export function undoChanges(
  form: DescribedForm,
  before: DescribedForm,
  applied: Partial<DescribedForm>
): { restore: Partial<DescribedForm>; kept: number } {
  const restore: Partial<DescribedForm> = {};
  let kept = 0;
  const same = (key: keyof DescribedForm) => isEqual(form[key], key in applied ? applied[key] : before[key]);
  // The Knowledge fields only make sense together.
  const groups: (keyof DescribedForm)[][] = [
    ["name"], ["description"], ["instructions"], ["starter_messages"], ["pilot"], [...KNOWLEDGE], ...DRAFT_TOOLS.map((tool) => [tool]),
  ];
  for (const group of groups) {
    if (!group.some((key) => key in applied)) continue;
    if (group.every(same)) for (const key of group) Object.assign(restore, { [key]: before[key] });
    else kept += 1;
  }
  return { restore, kept };
}

/** The lines two texts do not share, so that a line that got lost is seen. */
export function lineChanges(before: string, after: string): { removed: string[]; added: string[] } {
  const lines = (text: string) => text.split("\n").map((line) => line.trim()).filter(Boolean);
  const [old, now] = [lines(before), lines(after)];
  return { removed: old.filter((line) => !now.includes(line)), added: now.filter((line) => !old.includes(line)) };
}

export async function draftFromDescription(
  request: string,
  form: DescribedForm,
  options: { mayChooseTemplate: boolean; answers: { question: string; answer: string }[] | null; signal: AbortSignal; fallback: string }
): Promise<AgentDraftProposal> {
  const response = await fetch("/api/persona/draft-from-description", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    signal: options.signal,
    body: JSON.stringify({
      request,
      form: {
        name: form.name,
        description: form.description,
        instructions: form.instructions,
        starters: filled(form.starter_messages),
        template: form.pilot,
        library_ids: libraries(form),
        tools: DRAFT_TOOLS.filter((tool) => form[tool]),
      },
      may_choose_template: options.mayChooseTemplate,
      answers: options.answers,
    }),
  });
  if (!response.ok) throw new Error(await parseErrorDetail(response, options.fallback));
  return response.json();
}
