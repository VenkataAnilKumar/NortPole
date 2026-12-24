import React from "react";
import { render, screen, setupUser, waitFor } from "@tests/setup/test-utils";
import { CopyAgentModal } from "@/lib/agents/components/CopyAgentModal";

const go = jest.fn();
jest.mock("@opal/navigation", () => ({
  ...jest.requireActual("@opal/navigation"),
  useNavigation: () => ({ go }),
}));

const NOTHING = { libraries: 0, folders: 0, documents: 0, files: 0, tools: 0, model: false };

function answer(ok: boolean, body: unknown) {
  global.fetch = jest.fn(async () => ({ ok, json: async () => body })) as unknown as typeof fetch;
}

async function makeCopy() {
  const user = setupUser();
  render(<CopyAgentModal agent={{ id: 7, name: "Contract helper" }} onClose={jest.fn()} />);
  expect(global.fetch).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Make my own copy" }));
  return user;
}

describe("CopyAgentModal", () => {
  it("lists what was left out, by count", async () => {
    answer(true, {
      id: 9,
      name: "Copy of Contract helper",
      left_out: { ...NOTHING, libraries: 1, files: 2, model: true },
      needs_publishing: true,
    });
    const user = await makeCopy();
    expect(await screen.findByText("Your copy is ready")).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith("/api/persona/7/copy", expect.objectContaining({ method: "POST" }));
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "1 Knowledge library",
      "2 uploaded files",
      "The agent's model. Your copy uses the workspace default.",
    ]);
    expect(screen.getByText("Test and publish it before you use it in Chat.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Open my copy" }));
    expect(go).toHaveBeenCalledWith("/app/agents/edit/9");
  });

  it("says nothing about left-out parts when the copy is complete", async () => {
    answer(true, { id: 9, name: "Copy", left_out: NOTHING, needs_publishing: false });
    await makeCopy();
    expect(await screen.findByText("Your copy is ready")).toBeInTheDocument();
    expect(screen.queryByText("What was left out")).not.toBeInTheDocument();
    expect(screen.queryByText(/Test and publish/)).not.toBeInTheDocument();
  });

  it("stays open so that a failed copy can be tried again", async () => {
    answer(false, { detail: "This agent can't be copied." });
    await makeCopy();
    await waitFor(() => expect(screen.getByRole("button", { name: "Make my own copy" })).toBeEnabled());
    expect(screen.queryByText("Your copy is ready")).not.toBeInTheDocument();
  });
});
