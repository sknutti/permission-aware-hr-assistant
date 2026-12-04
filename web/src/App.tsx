import { type FormEvent, Suspense, use, useId, useState } from "react";
import { type Api, ApiError, type Person, type SourceDocument, type Summary } from "./api";

type Props = {
  api: Api;
  /** Whom the caller may summarize. Suggestions only: any id can still be typed and sent. */
  people: Promise<Person[]>;
  username: string;
  onSignOut: () => void;
};

function Suggestions({ id, people }: { id: string; people: Promise<Person[]> }) {
  return (
    <datalist id={id}>
      {use(people).map((p) => (
        <option key={p.id} value={p.id} label={`${p.name}, ${p.title}`} />
      ))}
    </datalist>
  );
}

/** Each cited document's number, in order of first citation. */
function numbering(summary: Summary): Map<string, number> {
  const numbers = new Map<string, number>();
  for (const claim of summary.summary) {
    for (const docId of claim.doc_ids) {
      if (!numbers.has(docId)) numbers.set(docId, numbers.size + 1);
    }
  }
  return numbers;
}

type Result =
  | { state: "idle" }
  | { state: "loading"; employeeId: string }
  | { state: "done"; summary: Summary }
  | { state: "failed"; message: string };

type Source = { docId: string; doc: SourceDocument | null; message?: string };

/** What went wrong, in a sentence. A 403 is the answer for "not yours to see", whether or
 * not the thing exists: the API never says which. */
function explain(error: unknown, action: "summarize" | "view", id: string): string {
  const status = error instanceof ApiError ? error.status : 0;
  switch (status) {
    case 403:
      return `You may not ${action} ${id}.`;
    case 401:
      return "Your session ended. Sign in again.";
    case 429:
    case 503:
      return "The service is busy. Try again in a moment.";
    default:
      return "Something went wrong. Try again.";
  }
}

/** The source's Markdown as text: "# " lines become headings, blank lines split paragraphs.
 * Rendered as React text, never as HTML. */
function SourceText({ text }: { text: string }) {
  const blocks = text.split(/\n\s*\n/).filter((b) => b.trim() !== "");
  return blocks.map((block, i) =>
    block.startsWith("# ") ? <h3 key={i}>{block.slice(2)}</h3> : <p key={i}>{block}</p>,
  );
}

export function App({ api, people, username, onSignOut }: Props) {
  const listId = useId();
  const [employeeId, setEmployeeId] = useState("");
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<Result>({ state: "idle" });
  const [source, setSource] = useState<Source | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const id = employeeId.trim();
    const asked = question.trim();
    setResult({ state: "loading", employeeId: id });
    setSource(null);
    try {
      setResult({ state: "done", summary: await api.summarize(id, asked || undefined) });
    } catch (error) {
      setResult({ state: "failed", message: explain(error, "summarize", id) });
    }
  }

  async function open(docId: string) {
    setSource({ docId, doc: null });
    // A slower answer for an earlier click must not replace the one now open.
    const settle = (next: Source) => setSource((now) => (now?.docId === docId ? next : now));
    try {
      settle({ docId, doc: await api.document(docId) });
    } catch (error) {
      settle({ docId, doc: null, message: explain(error, "view", docId) });
    }
  }

  const summary = result.state === "done" ? result.summary : null;
  const numbers = summary === null ? new Map<string, number>() : numbering(summary);

  return (
    <div className="app">
      <header>
        <h1>HR assistant</h1>
        <span>{username}</span>
        <button type="button" onClick={onSignOut}>
          Sign out
        </button>
      </header>
      <form onSubmit={submit}>
        <label>
          Employee ID
          <input
            value={employeeId}
            onChange={(e) => setEmployeeId(e.target.value)}
            list={listId}
            autoComplete="off"
            required
          />
          <Suspense>
            <Suggestions id={listId} people={people} />
          </Suspense>
        </label>
        <label className="question">
          Question
          <input value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={500} />
        </label>
        <button type="submit" disabled={result.state === "loading"}>
          Summarize
        </button>
      </form>
      {result.state === "loading" && <p className="status">Summarizing {result.employeeId}…</p>}
      {result.state === "failed" && (
        <p className="error" role="alert">
          {result.message}
        </p>
      )}
      {summary !== null && (
        <section>
          <p className="draft">AI-generated draft — verify against source</p>
          <ul>
            {summary.summary.map((claim) => (
              <li key={claim.claim}>
                {claim.claim}
                {claim.doc_ids.map((docId) => (
                  <button
                    key={docId}
                    type="button"
                    className="cite"
                    aria-label={`Source ${numbers.get(docId)}: ${docId}`}
                    aria-pressed={source?.docId === docId}
                    onClick={() => void open(docId)}
                  >
                    [{numbers.get(docId)}]
                  </button>
                ))}
              </li>
            ))}
          </ul>
          {summary.flagged.length > 0 && (
            <p className="warning">
              Instructions to an AI found and ignored in:{" "}
              {summary.flagged.map((docId) => (
                <button
                  key={docId}
                  type="button"
                  aria-pressed={source?.docId === docId}
                  onClick={() => void open(docId)}
                >
                  {docId}
                </button>
              ))}
            </p>
          )}
        </section>
      )}
      {source !== null && (
        <section className="source" aria-label={source.docId}>
          <h2>{source.docId}</h2>
          {source.message !== undefined ? (
            <p className="error" role="alert">
              {source.message}
            </p>
          ) : source.doc === null ? (
            <p className="status">Loading…</p>
          ) : (
            <SourceText text={source.doc.text} />
          )}
        </section>
      )}
    </div>
  );
}
