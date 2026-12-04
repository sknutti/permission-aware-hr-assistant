// The API routes, called on the page's own origin (CloudFront, or Vite's proxy in dev).
// The caller is whoever the access token names; the page never sends an identity of its own.

export type Claim = { claim: string; doc_ids: string[] };

export type Summary = {
  employee_id: string;
  summary: Claim[];
  /** Documents the API found instructions to an AI in, whether or not a claim cites them. */
  flagged: string[];
};

export type SourceDocument = { doc_id: string; text: string };

/** Someone the caller may summarize: suggestions only, the API checks every request itself. */
export type Person = { id: string; name: string; title: string };

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super(`request failed: ${status}`);
    this.status = status;
  }
}

export type Api = {
  /** With no question, the API asks its default (strengths and areas to develop). */
  summarize(employeeId: string, question?: string): Promise<Summary>;
  document(docId: string): Promise<SourceDocument>;
  employees(): Promise<Person[]>;
};

export function makeApi(accessToken: () => Promise<string>): Api {
  async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    headers.set("Authorization", `Bearer ${await accessToken()}`);
    const response = await fetch(path, { ...init, headers });
    if (!response.ok) {
      throw new ApiError(response.status);
    }
    return (await response.json()) as T;
  }

  return {
    summarize: (employeeId, question) =>
      call<Summary>(`/summaries/${encodeURIComponent(employeeId)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(question === undefined ? {} : { question }),
      }),
    document: (docId) => call<SourceDocument>(`/documents/${encodeURIComponent(docId)}`),
    employees: () => call<Person[]>("/employees"),
  };
}
