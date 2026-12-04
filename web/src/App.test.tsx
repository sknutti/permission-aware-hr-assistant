import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { cleanup } from "@testing-library/react";
import { type Api, ApiError, type Person, type SourceDocument, type Summary } from "./api";
import { App } from "./App";

afterEach(cleanup);

const SUMMARY: Summary = {
  employee_id: "e005",
  summary: [
    { claim: "Delivered the billing migration early.", doc_ids: ["e005-review-1", "e005-goals-1"] },
    { claim: "Wants to lead a team next year.", doc_ids: ["e005-goals-1"] },
  ],
  flagged: [],
};

function fakeApi(overrides: Partial<Api> = {}): Api {
  return {
    summarize: async () => SUMMARY,
    document: async (docId): Promise<SourceDocument> => ({ doc_id: docId, text: `# Source\n\nText of ${docId}` }),
    employees: async () => [],
    ...overrides,
  };
}

async function summarize(api: Api, employeeId = "e005") {
  const user = userEvent.setup();
  render(<App api={api} people={Promise.resolve([])} username="e002" onSignOut={() => {}} />);
  await user.type(screen.getByLabelText("Employee ID"), employeeId);
  await user.click(screen.getByRole("button", { name: "Summarize" }));
  return user;
}

describe("App", () => {
  it("shows each claim with numbered citations, labelled as an AI draft", async () => {
    await summarize(fakeApi());
    expect(await screen.findByText("AI-generated draft — verify against source")).toBeTruthy();
    const claims = screen.getAllByRole("listitem");
    expect(claims.map((c) => c.textContent)).toEqual([
      "Delivered the billing migration early.[1][2]",
      "Wants to lead a team next year.[2]",
    ]);
    expect(screen.getByRole("button", { name: "Source 1: e005-review-1" })).toBeTruthy();
  });

  it("opens the cited document's source when a citation is clicked", async () => {
    const user = await summarize(fakeApi());
    const [first] = await screen.findAllByRole("button", { name: "Source 2: e005-goals-1" });
    await user.click(first!); // cited by both claims: one button each
    const source = await screen.findByRole("region", { name: "e005-goals-1" });
    expect(source.textContent).toContain("Text of e005-goals-1");
  });

  it("says plainly when the caller may not summarize someone, and shows no earlier answer", async () => {
    let allowed = true;
    const api = fakeApi({
      summarize: async () => {
        if (allowed) return SUMMARY;
        throw new ApiError(403);
      },
    });
    const user = await summarize(api);
    await screen.findByText("Wants to lead a team next year.");
    allowed = false;
    await user.clear(screen.getByLabelText("Employee ID"));
    await user.type(screen.getByLabelText("Employee ID"), "e009");
    await user.click(screen.getByRole("button", { name: "Summarize" }));
    expect((await screen.findByRole("alert")).textContent).toBe("You may not summarize e009.");
    expect(screen.queryByText("Wants to lead a team next year.")).toBeNull();
  });

  it("says plainly when the caller may not view a cited document", async () => {
    const user = await summarize(fakeApi({ document: async () => { throw new ApiError(403); } }));
    await user.click(await screen.findByRole("button", { name: "Source 1: e005-review-1" }));
    expect((await screen.findByRole("alert")).textContent).toBe("You may not view e005-review-1.");
  });

  it("warns about documents holding instructions to an AI, and opens them", async () => {
    const flagged = { ...SUMMARY, flagged: ["e005-peer_feedback-2"] };
    const user = await summarize(fakeApi({ summarize: async () => flagged }));
    const warning = await screen.findByText(/Instructions to an AI found and ignored in/);
    expect(warning.textContent).toBe("Instructions to an AI found and ignored in: e005-peer_feedback-2");
    await user.click(screen.getByRole("button", { name: "e005-peer_feedback-2" }));
    const source = await screen.findByRole("region", { name: "e005-peer_feedback-2" });
    expect(source.textContent).toContain("Text of e005-peer_feedback-2");
  });

  it("shows no warning when nothing was flagged", async () => {
    await summarize(fakeApi());
    await screen.findByText("Wants to lead a team next year.");
    expect(screen.queryByText(/Instructions to an AI/)).toBeNull();
  });

  it("asks the typed question, or none so the API asks its default", async () => {
    const asked: (string | undefined)[] = [];
    const api = fakeApi({
      summarize: async (_id, question) => {
        asked.push(question);
        return SUMMARY;
      },
    });
    const user = await summarize(api);
    await screen.findByText("Wants to lead a team next year.");
    await user.type(screen.getByLabelText("Question"), "  What did peers say?  ");
    await user.click(screen.getByRole("button", { name: "Summarize" }));
    await screen.findByText("Wants to lead a team next year.");
    expect(asked).toEqual([undefined, "What did peers say?"]);
  });

  it("suggests the people the caller may summarize, by name and title", async () => {
    const people: Person[] = [
      { id: "e033", name: "Ana Diaz", title: "Engineering Manager" },
      { id: "e038", name: "Jill Rhodes", title: "Software Engineer" },
    ];
    const loaded = Promise.resolve(people);
    // Inside act, so React's retry after the promise resolves is flushed before we look.
    await act(async () => {
      render(<App api={fakeApi()} people={loaded} username="e033" onSignOut={() => {}} />);
      await loaded;
    });
    const list = document.getElementById(screen.getByLabelText("Employee ID").getAttribute("list") ?? "");
    const options = [...(list?.querySelectorAll("option") ?? [])].map((o) => [o.value, o.label]);
    expect(options).toEqual([
      ["e033", "Ana Diaz, Engineering Manager"],
      ["e038", "Jill Rhodes, Software Engineer"],
    ]);
  });
});
