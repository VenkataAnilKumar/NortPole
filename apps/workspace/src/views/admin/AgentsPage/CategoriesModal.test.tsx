import { SWRConfig } from "swr";
import { render, screen, setupUser, waitFor } from "@tests/setup/test-utils";
import { toast } from "@opal/layouts";
import { CategoriesModal } from "@/views/admin/AgentsPage/CategoriesModal";

let labels: { id: number; name: string; is_category: boolean }[];
const requests: [string, string, unknown][] = [];
let refuse: string | null;

function open() {
  labels = [
    { id: 1, name: "Sales", is_category: true },
    { id: 2, name: "Legal", is_category: true },
    { id: 3, name: "urgent", is_category: false },
  ];
  requests.length = 0;
  refuse = null;
  global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method !== "GET") {
      requests.push([method, String(url), init?.body ? JSON.parse(String(init.body)) : null]);
      if (refuse) return { ok: false, status: 409, json: async () => ({ detail: refuse }) };
      if (method === "POST") labels = [...labels, { id: 4, name: "Finance", is_category: true }];
      if (method === "DELETE") labels = labels.filter((l) => l.id !== 2);
      if (method === "PATCH") labels = labels.map((l) => (l.id === 2 ? { ...l, name: "Law" } : l));
    }
    return { ok: true, status: 200, json: async () => labels };
  }) as unknown as typeof fetch;
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <CategoriesModal onClose={jest.fn()} />
    </SWRConfig>
  );
  return setupUser();
}
const names = () => screen.queryAllByRole("listitem").map((row) => row.textContent);

it("lists the categories, not the labels, and adds one", async () => {
  const user = open();
  await screen.findByText("Legal");
  expect(names()).toEqual(["Legal", "Sales"]);
  await user.type(screen.getByRole("textbox", { name: "New category name" }), "  Finance {Enter}");
  await waitFor(() => expect(names()).toEqual(["Finance", "Legal", "Sales"]));
  expect(requests).toEqual([["POST", "/api/admin/persona/category", { name: "Finance" }]]);
  expect(screen.getByRole("textbox", { name: "New category name" })).toHaveValue("");
});

it("renames, and asks before it deletes", async () => {
  const user = open();
  await user.click(await screen.findByRole("button", { name: "Rename Legal" }));
  const input = screen.getByRole("textbox", { name: "New name for Legal" });
  await user.clear(input);
  await user.type(input, "Law{Enter}");
  await screen.findByText("Law");
  await user.click(screen.getByRole("button", { name: "Delete Law" }));
  expect(requests).toEqual([["PATCH", "/api/admin/persona/label/2", { label_name: "Law" }]]);
  await user.click(screen.getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(names()).toEqual(["Sales"]));
  expect(requests[1]).toEqual(["DELETE", "/api/admin/persona/label/2", null]);
});

it("keeps what was typed when the server refuses", async () => {
  const shown = jest.spyOn(toast, "error").mockReturnValue("");
  const user = open();
  await screen.findByText("Legal");
  refuse = "A category with this name already exists.";
  const input = screen.getByRole("textbox", { name: "New category name" });
  await user.type(input, "legal{Enter}");
  await waitFor(() => expect(shown).toHaveBeenCalledWith(refuse));
  expect(input).toHaveValue("legal");
  expect(names()).toEqual(["Legal", "Sales"]);
});
