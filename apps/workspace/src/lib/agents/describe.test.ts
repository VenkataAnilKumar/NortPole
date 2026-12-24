import {
  applyChanges,
  lineChanges,
  suggestedChanges,
  undoChanges,
  type AgentDraftProposal,
  type DescribedForm,
} from "@/lib/agents/describe";
import { AGENT_PILOTS } from "@/lib/agents/pilots";

const form = (fields: Partial<DescribedForm> = {}): DescribedForm => ({
  name: "", description: "", instructions: "", starter_messages: ["", "", "", ""], pilot: null,
  enable_knowledge: false, document_set_ids: [], document_ids: [], hierarchy_node_ids: [], user_file_ids: [],
  web_search: false, open_url: false, code_interpreter: false, image_generation: false,
  ...fields,
});
const proposal = (fields: Partial<AgentDraftProposal> = {}): AgentDraftProposal => ({
  questions: [], name: null, description: null, instructions: null, starters: null, template: null,
  add_libraries: [], remove_libraries: [], add_tools: [], remove_tools: [],
  ...fields,
});
const library = (id: number) => ({ id, name: `Library ${id}`, why: "", related: true });
const applied = (from: DescribedForm, fields: Partial<AgentDraftProposal>) => applyChanges(from, suggestedChanges(proposal(fields), from));

it("lists only what would change in the form as it is now", () => {
  const now = form({ name: "Travel ", instructions: "You help.", starter_messages: ["Hi", "", "", ""], enable_knowledge: true, document_set_ids: [1], web_search: true });
  expect(suggestedChanges(proposal({
    name: "Travel", instructions: "You help.", starters: ["Hi"], add_libraries: [library(1), library(2)],
    remove_libraries: [library(3)], add_tools: [{ name: "web_search", why: "" }], remove_tools: ["open_url"],
  }), now).map((change) => change.id)).toEqual(["library:2"]);
});

it("fills in the fields and nothing else", () => {
  const fields = applied(form(), { name: "Travel", starters: ["Hi", "Hello"], add_libraries: [library(2)], add_tools: [{ name: "open_url", why: "" }] });
  expect(fields).toEqual({
    name: "Travel", starter_messages: ["Hi", "Hello", "", ""], open_url: true,
    enable_knowledge: true, document_set_ids: [2], document_ids: [], hierarchy_node_ids: [], user_file_ids: [],
  });
});

it("never opens all Knowledge by removing the last library", () => {
  const one = form({ enable_knowledge: true, document_set_ids: [1] });
  expect(applied(one, { remove_libraries: [library(1)] })).toEqual({ enable_knowledge: false, document_set_ids: [] });
  expect(applied({ ...one, document_ids: ["d"] }, { remove_libraries: [library(1)] })).toEqual({ document_set_ids: [] });
  expect(applied({ ...one, document_set_ids: [1, 2] }, { remove_libraries: [library(1)] })).toEqual({ document_set_ids: [2] });
});

it("does not bring back sources from before Knowledge was turned off", () => {
  const off = form({ document_set_ids: [7], document_ids: ["secret"], hierarchy_node_ids: [4], user_file_ids: ["f"] });
  expect(applied(off, { add_libraries: [library(1)] })).toEqual({
    enable_knowledge: true, document_set_ids: [1], document_ids: [], hierarchy_node_ids: [], user_file_ids: [],
  });
});

it("keeps the tested instructions of a template, once, and turns on no actions", () => {
  const fields = { template: "research", instructions: "You write about suppliers.", add_tools: [{ name: "web_search", why: "" }] } as const;
  const next = applied(form(), { ...fields, add_tools: [...fields.add_tools], add_libraries: [library(1)] });
  expect(next.instructions).toBe(`${AGENT_PILOTS.research.instructions}\n\nYou write about suppliers.`);
  expect(next).toMatchObject({ pilot: "research", enable_knowledge: true, document_set_ids: [1] });
  expect(next).not.toHaveProperty("web_search");
  expect(applied(form({ ...next }), { template: "reporting" }).instructions).toContain("You write about suppliers.");
  // Reads an upload, so it needs no Knowledge.
  expect(applied(form(), { template: "meeting-recap", add_libraries: [library(1)] })).not.toHaveProperty("document_set_ids");
  expect(applied(form({ enable_knowledge: true }), { template: "meeting-recap" })).toMatchObject({ pilot: "meeting-recap", enable_knowledge: false });
});

it("undoes what it did and keeps what the person changed since", () => {
  const before = form({ name: "Old", enable_knowledge: true, document_set_ids: [1] });
  const fields = applied(before, { name: "New", instructions: "You help.", add_libraries: [library(2)] });
  const after = { ...before, ...fields };
  expect({ ...after, ...undoChanges(after, before, fields).restore }).toEqual(before);
  const edited = { ...after, instructions: "Mine", document_ids: ["added"] };
  const { restore, kept } = undoChanges(edited, before, fields);
  expect([restore, kept]).toEqual([{ name: "Old" }, 2]);
});

it("shows lines that went missing", () => {
  expect(lineChanges("You help.\nNever promise a discount.", "You help.\nBe brief.")).toEqual({
    removed: ["Never promise a discount."], added: ["Be brief."],
  });
});
