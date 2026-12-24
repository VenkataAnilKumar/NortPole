import { Form, Formik, useFormikContext } from "formik";
import { render, screen, setupUser, waitFor } from "@tests/setup/test-utils";
import DescribeAgentPanel from "@/views/AgentEditorPage/DescribeAgentPanel";
import type { AgentDraftProposal, DescribedForm } from "@/lib/agents/describe";

const EMPTY: DescribedForm = {
  name: "", description: "", instructions: "", starter_messages: ["", "", "", ""], pilot: null,
  enable_knowledge: false, document_set_ids: [], document_ids: [], hierarchy_node_ids: [], user_file_ids: [],
  web_search: false, open_url: false, code_interpreter: false, image_generation: false,
};
const NOTHING: AgentDraftProposal = {
  questions: [], name: null, description: null, instructions: null, starters: null, template: null,
  add_libraries: [], remove_libraries: [], add_tools: [], remove_tools: [],
};
const DRAFT: AgentDraftProposal = {
  ...NOTHING, name: "Travel helper", instructions: "You help.", template: "research",
  add_libraries: [
    { id: 3, name: "HR policies", why: "Has the rules", related: true },
    { id: 4, name: "Brand guide", why: "", related: false },
  ], add_tools: [{ name: "web_search", why: "Rates" }],
};

let form: DescribedForm;
const saved = jest.fn();
const sent: { request: string; answers: unknown; form: Record<string, unknown> }[] = [];
let replies: (Partial<AgentDraftProposal> | string | Promise<never>)[];

function Watch() {
  form = useFormikContext<DescribedForm>().values;
  return null;
}
function open(values: Partial<DescribedForm> = {}, ...answers: typeof replies) {
  saved.mockClear();
  sent.length = 0;
  replies = answers;
  global.fetch = jest.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
    sent.push(JSON.parse(String(init?.body)));
    const reply = await replies.shift();
    if (typeof reply === "string") return { ok: false, status: 502, json: async () => ({ detail: reply }) };
    return { ok: true, status: 200, json: async () => ({ ...NOTHING, ...reply }) };
  }) as unknown as typeof fetch;
  render(
    <Formik initialValues={{ ...EMPTY, ...values }} onSubmit={saved}>
      <Form>
        <DescribeAgentPanel mayChooseTemplate />
        <Watch />
      </Form>
    </Formik>
  );
  return setupUser();
}
const button = (name: string | RegExp) => screen.getByRole("button", { name });

it("fills in the form after the person agrees, and undoes it", async () => {
  const user = open({}, DRAFT);
  await user.type(screen.getByRole("textbox", { name: "Describe the job" }), "Answer travel questions");
  await user.click(button("Fill in the form"));
  await screen.findByText("6 suggested changes");
  expect(form).toEqual(EMPTY);
  expect(screen.getByText("Why: Has the rules")).toBeInTheDocument();
  // What makes it another kind of agent, or lets it do more, is for the person to tick.
  expect(screen.getAllByRole("checkbox").map((box) => [box.getAttribute("aria-label"), box.getAttribute("aria-checked")])).toEqual([
    ["Name", "true"], ["Instructions", "true"], ["Use the Research template instead of a plain agent", "false"],
    ["Use the library HR policies", "true"], ["Use the library Brand guide", "false"], ["Turn on Web Search", "false"],
  ]);
  await user.click(screen.getByRole("checkbox", { name: "Name" }));
  await user.click(button("Apply 2 changes"));
  expect(form).toEqual({ ...EMPTY, instructions: "You help.", enable_knowledge: true, document_set_ids: [3] });
  expect(saved).not.toHaveBeenCalled();
  await user.click(button("Undo"));
  await waitFor(() => expect(form).toEqual(EMPTY));
});

it("turns on no actions next to a template", async () => {
  const user = open({}, DRAFT);
  await user.type(screen.getByRole("textbox"), "Brief me on suppliers");
  await user.click(button("Fill in the form"));
  await user.click(await screen.findByRole("checkbox", { name: "Turn on Web Search" }));
  await user.click(screen.getByRole("checkbox", { name: /Research template/ }));
  expect(screen.getByRole("checkbox", { name: "Turn on Web Search" })).toHaveAttribute("aria-checked", "false");
  await user.click(button("Apply 4 changes"));
  expect(form).toMatchObject({ pilot: "research", web_search: false });
});

it("asks questions first, and Enter in an answer does not save the agent", async () => {
  const user = open({}, { questions: ["Who uses it?", "What for?"] }, { name: "Invoices" });
  await user.type(screen.getByRole("textbox"), "invoices");
  await user.click(button("Fill in the form"));
  await user.type(await screen.findByRole("textbox", { name: "Who uses it?" }), "Finance{Enter}");
  expect(saved).not.toHaveBeenCalled();
  await user.click(button("Continue"));
  await screen.findByText("1 suggested change");
  expect(sent.map((body) => body.answers)).toEqual([null, [{ question: "Who uses it?", answer: "Finance" }, { question: "What for?", answer: "" }]]);
});

it("changes an agent that has instructions, and shows the line that would go", async () => {
  const user = open(
    { instructions: "You help.\nNever promise a discount.", enable_knowledge: false, document_set_ids: [9] },
    {
      instructions: "You help.\nBe brief.", add_tools: [{ name: "web_search", why: "" }],
      add_libraries: [{ id: 4, name: "Support tickets", why: "", related: false }],
    }
  );
  await user.type(screen.getByRole("textbox", { name: "Ask for a change" }), "Be brief and use the web");
  await user.click(button("Suggest changes"));
  expect((await screen.findByText("Never promise a discount.")).tagName).toBe("DEL");
  // The person never named this one.
  expect(screen.getByRole("checkbox", { name: "Use the library Support tickets" })).toHaveAttribute("aria-checked", "false");
  // Asked for, so it is ticked. A library that is not in use is not sent as one.
  expect(screen.getByRole("checkbox", { name: "Turn on Web Search" })).toHaveAttribute("aria-checked", "true");
  expect(sent[0]?.form.library_ids).toEqual([]);
});

it("leaves the form alone after a failure or a stop", async () => {
  const user = open({ name: "Mine" }, "The model took too long. Nothing was changed.", new Promise<never>(() => {}));
  await user.type(screen.getByRole("textbox"), "Answer travel questions");
  await user.click(button("Fill in the form"));
  expect(await screen.findByRole("alert")).toHaveTextContent("took too long");
  await user.click(button("Fill in the form"));
  await user.click(button("Stop"));
  expect(screen.getByRole("status")).toHaveTextContent("Stopped");
  expect(form).toEqual({ ...EMPTY, name: "Mine" });
  expect(screen.getByRole("textbox")).toHaveValue("Answer travel questions");
});
