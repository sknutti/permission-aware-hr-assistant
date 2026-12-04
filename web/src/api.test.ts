import { afterEach, describe, expect, it, vi } from "vitest";
import { makeApi } from "./api";

afterEach(() => vi.unstubAllGlobals());

/** The bodies POSTed, with fetch answering every call with an empty summary. */
function recordBodies(): unknown[] {
  const bodies: unknown[] = [];
  vi.stubGlobal("fetch", async (_path: string, init: RequestInit) => {
    bodies.push(JSON.parse(String(init.body)));
    return new Response(JSON.stringify({ employee_id: "e038", summary: [], flagged: [] }));
  });
  return bodies;
}

describe("makeApi", () => {
  it("sends the question as the API's SummaryRequest, or an empty body for its default", async () => {
    const bodies = recordBodies();
    const api = makeApi(async () => "token");
    await api.summarize("e038", "What did peers say?");
    await api.summarize("e038");
    expect(bodies).toEqual([{ question: "What did peers say?" }, {}]);
  });
});
