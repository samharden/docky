import { useEffect, useRef, useState } from "react";
import { ArrowRight, Check, Settings2, Sparkles, X } from "lucide-react";
import { AISettings, Modal, cost, type Usage } from "./AISettings";
import { api, type Field, type Spec, type Project, type Format } from "./types";

export const types = {
  text: "Text",
  date: "Date",
  email: "Email",
  phone: "Phone",
  currency: "Currency",
  number: "Number",
  choice: "Multiple choice",
  check: "Checkbox",
};
export function FormatSelect({
  value,
  change,
}: {
  value: Format;
  change: (v: Format) => void;
}) {
  return (
    <select
      aria-label="Answer type"
      value={value}
      onChange={(e) => change(e.target.value as Format)}
    >
      {Object.entries(types)
        .filter(([k]) => k !== "choice" && k !== "check")
        .map(([k, v]) => (
          <option key={k} value={k}>
            {v}
          </option>
        ))}
    </select>
  );
}
type Tip = {
  prompt: string;
  format: Format;
  confidence: number | null;
  role: string;
  printed?: boolean;
};
type Tips = Record<string, Tip>;
type Plan = {
  local: Tips;
  rows: Tips;
  tokens: number;
  pending: {
    batch: string;
    fields: Record<string, unknown>;
    estimate: number;
  }[];
};
type Props = {
  p: Project;
  close: () => void;
  save: (s: Spec) => void;
  fields: (k: string) => Field[];
};

export function SmartMapping({ p, close, save, fields }: Props) {
  const [plan, setPlan] = useState<Plan>();
  const [usage, setUsage] = useState<Usage>();
  const [settings, setSettings] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [mode, setMode] = useState<"start" | "offline" | "review">("start");
  const stop = useRef(false);
  const url = "projects/" + p.id + "/mapping";
  useEffect(() => {
    Promise.all([api<Usage>("jev"), api<Plan>(url + "?revision=" + p.revision)])
      .then(([u, d]) => {
        setUsage(u);
        setPlan(d);
      })
      .catch((e) => setError(e.message));
    return () => {
      stop.current = true;
    };
  }, [url, p.revision]);
  async function analyze() {
    if (!plan || busy) return;
    setBusy(true);
    stop.current = false;
    setError("");
    let next = plan;
    try {
      for (const { batch } of plan.pending) {
        if (stop.current) break;
        const result = await api<Pick<Plan, "rows" | "tokens">>(url, {
          revision: p.revision,
          batch,
        });
        next = {
          ...next,
          pending: next.pending.slice(1),
          rows: { ...next.rows, ...result.rows },
          tokens: next.tokens + result.tokens,
        };
        setPlan(next);
      }
      if (!next.pending.length) setMode("review");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const complete = Object.keys(plan?.rows ?? {}).length;
  const total = Object.keys(plan?.local ?? {}).length;
  return (
    <Modal
      wide={mode !== "start"}
      title={mode === "start" ? "Smart mapping" : "Review suggestions"}
      close={close}
    >
      {settings && (
        <AISettings close={() => setSettings(false)} changed={setUsage} />
      )}
      {mode === "start" ? (
        <div className="ai-body">
          {error && (
            <div role="alert" className="ai-error">
              {error}
            </div>
          )}
          {plan && usage ? (
            <>
              <div className="row wrap">
                <b className="grow">{p.documentName}</b>
                <button
                  className="plain"
                  disabled={busy}
                  onClick={() => setSettings(true)}
                >
                  <Settings2 />
                  AI settings
                </button>
              </div>
              <p>
                Review labels and answer types for {total} supported{" "}
                {p.word ? "Word" : "PDF"} fields. Only accepted changes will be
                saved to this interview.
              </p>
              <div className="ai-meter">
                <div className="row">
                  <Sparkles />
                  <b>Jev · TypeSafe</b>
                  <div className="grow" />
                  {usage.configured ? "Key saved" : "Key needed"}
                </div>
                {plan.pending.length > 0 && (
                  <div>
                    Estimated cost for {total - complete} fields ·{" "}
                    <b>
                      {cost(
                        plan.pending.reduce((n, b) => n + b.estimate, 0),
                        usage.rate,
                      )}
                    </b>
                  </div>
                )}
                <div>
                  {complete} of {total} fields cached ·{" "}
                  {plan.tokens.toLocaleString()} input tokens ·{" "}
                  {cost(plan.tokens, usage.rate)}
                </div>
                {busy && (
                  <progress
                    aria-label="Fields analyzed"
                    value={complete}
                    max={total}
                  />
                )}
              </div>
              {!!plan.pending.length && (
                <>
                  <p>
                    Analyze sends field names, labels, choices, page numbers,
                    field types and nearby printed text to TypeSafe. The
                    document and interview answers stay here. Labels placed on a
                    fillable copy are included. Use public blank forms only.
                  </p>
                  <details>
                    <summary>Preview field data to be sent</summary>
                    <pre>
                      {JSON.stringify(
                        plan.pending.flatMap((b) => Object.entries(b.fields)),
                        null,
                        2,
                      )}
                    </pre>
                  </details>
                </>
              )}
              <div className="row wrap ai-controls">
                {busy ? (
                  <button
                    onClick={() => {
                      stop.current = true;
                    }}
                  >
                    Stop after this batch
                  </button>
                ) : (
                  <>
                    {!!complete && (
                      <button
                        className="primary"
                        onClick={() => setMode("review")}
                      >
                        Review cached results
                      </button>
                    )}
                    {!!plan.pending.length &&
                      (usage.configured ? (
                        <button
                          className={complete ? "" : "primary"}
                          onClick={analyze}
                        >
                          <Sparkles />
                          {complete ? "Resume with Jev" : "Analyze with Jev"}
                        </button>
                      ) : (
                        <button
                          className="primary"
                          onClick={() => setSettings(true)}
                        >
                          Add API key
                        </button>
                      ))}
                    <button
                      disabled={!total}
                      onClick={() => setMode("offline")}
                    >
                      Use local suggestions
                    </button>
                  </>
                )}
              </div>
              <small>
                {busy
                  ? "Completed batches are saved as you go."
                  : "Local suggestions use built-in rules and cost nothing."}{" "}
                Recorded costs use reported tokens at ${usage.rate} per million.
                Estimates may vary.
              </small>
            </>
          ) : (
            !error && "Loading field details…"
          )}
        </div>
      ) : (
        plan &&
        usage && (
          <Review
            {...{ p, fields, save, close }}
            tips={mode === "review" ? plan.rows : plan.local}
            summary={
              mode === "review"
                ? "Jev · " +
                  plan.tokens.toLocaleString() +
                  " input tokens · " +
                  cost(plan.tokens, usage.rate)
                : "Local rules · Free"
            }
          />
        )
      )}
    </Modal>
  );
}
function Review({
  p,
  fields,
  save,
  close,
  tips,
  summary,
}: Props & { tips: Tips; summary: string }) {
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [decisions, setDecisions] = useState<Record<string, "yes" | "no">>({});
  const [edits, setEdits] = useState<Record<string, Partial<Tip>>>({});
  const items = p.spec.questions.flatMap((q) => {
    const originals = fields(q.id);
    const hints = originals.map((f) => tips[f.id]).filter(Boolean);
    if (!hints.length) return [];
    const tip = hints[0];
    const conflict =
      hints.some((h) => h.format !== tip.format || h.role !== tip.role) ||
      hints.length !== originals.length;
    const confidence =
      tip.confidence === null
        ? null
        : Math.min(...hints.map((h) => h.confidence!));
    const prompt = originals.length > 1 || !tip.prompt ? q.prompt : tip.prompt;
    const next = {
      ...tip,
      prompt,
      format: conflict ? q.format : tip.format,
      ...edits[q.id],
    };
    const changed = next.prompt.trim() !== q.prompt || next.format !== q.format;
    return [{ q, originals, next, confidence, changed, conflict }];
  });
  const chosen = items.filter(
    ({ q, changed }) => decisions[q.id] === "yes" && changed,
  );
  const filtered = items.filter(
    ({ q, originals, next, confidence, conflict, changed }) => {
      if (
        filter === "uncertain" &&
        !(conflict || q.review || (confidence !== null && confidence < 0.7))
      )
        return false;
      if (filter === "changes" && !changed) return false;
      if (filter === "selected" && decisions[q.id] !== "yes") return false;
      return [
        q.prompt,
        next.prompt,
        q.group,
        next.role,
        ...originals.map((f) => f.name),
      ]
        .join(" ")
        .toLowerCase()
        .includes(query.toLowerCase());
    },
  );
  function edit(id: string, value: Partial<Tip>) {
    setEdits({ ...edits, [id]: { ...edits[id], ...value } });
    setDecisions({ ...decisions, [id]: "yes" });
  }
  function apply() {
    const next = structuredClone(p.spec);
    for (const { q, next: tip } of chosen) {
      const target = next.questions.find((t) => t.id === q.id)!;
      target.prompt = tip.prompt.trim();
      target.format = tip.format;
    }
    close();
    save(next);
  }
  return (
    <>
      <div className="ai-filter">
        <b>{summary}</b>
        <p>
          Editing selects a change. Links and review flags stay in place.{" "}
          {Object.values(tips).some((t) => t.confidence !== null)
            ? "Confidence reflects Jev’s original label and type predictions. Verify roles separately."
            : ""}
        </p>
        <div className="row">
          <input
            aria-label="Find suggestion"
            type="search"
            placeholder="Find a question or field"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <select
            aria-label="Filter suggestions"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          >
            <option value="all">All questions ({items.length})</option>
            <option value="changes">Proposed changes</option>
            <option value="uncertain">Needs attention</option>
            <option value="selected">Selected</option>
          </select>
        </div>
      </div>
      <div className="ai-body suggestions">
        {!filtered.length && <p>No matching suggestions.</p>}
        {filtered.map(
          ({ q, originals, next, confidence, changed, conflict }) => {
            const selected = decisions[q.id] === "yes" && changed;
            const rejected = decisions[q.id] === "no";
            const similar = items.find(
              (t) =>
                t.q.id !== q.id &&
                t.next.prompt === next.prompt &&
                t.next.format === next.format &&
                t.next.role === next.role &&
                t.q.type === q.type,
            );
            return (
              <article key={q.id} className={selected ? "accepted" : ""}>
                <div className="row wrap">
                  <small className="grow">
                    {originals
                      .map((f) => "p" + f.page + " · " + f.name)
                      .join(" / ")}
                  </small>
                  {!conflict && next.role !== "other" && <em>{next.role}</em>}
                  {next.printed && (
                    <span className="certainty">Printed on PDF</span>
                  )}
                  {confidence !== null && (
                    <span
                      className={confidence < 0.7 ? "uncertain" : "certainty"}
                    >
                      {Math.round(confidence * 100)}% confidence
                    </span>
                  )}
                </div>
                <div className="compare">
                  <div>
                    <small>
                      Current · {types[q.type === "text" ? q.format : q.type]}
                    </small>
                    <div>{q.prompt}</div>
                  </div>
                  <ArrowRight />
                  <div>
                    <small>{edits[q.id] ? "Edited" : "Proposed"}</small>
                    <input
                      aria-label="Proposed label"
                      value={next.prompt}
                      maxLength={200}
                      onChange={(e) => edit(q.id, { prompt: e.target.value })}
                    />
                    {q.type === "text" ? (
                      <FormatSelect
                        value={next.format}
                        change={(format) => edit(q.id, { format })}
                      />
                    ) : (
                      <small>{types[q.type]} · Fixed by PDF</small>
                    )}
                  </div>
                </div>
                {originals.length > 1 && (
                  <small>
                    Already linked ·{" "}
                    {conflict
                      ? "Predictions differ. Check each destination."
                      : "Current label retained."}
                  </small>
                )}
                {similar && (
                  <small>
                    Similar question · p{similar.originals[0].page} ·{" "}
                    {similar.originals[0].name}. Check the person before
                    linking.
                  </small>
                )}
                <div className="row wrap decisions">
                  <small className="grow">
                    {q.review ? "Flagged for review" : q.group}
                  </small>
                  {changed ? (
                    <>
                      <button
                        className={selected ? "tinted" : ""}
                        aria-pressed={selected}
                        disabled={!next.prompt.trim()}
                        onClick={() =>
                          setDecisions({ ...decisions, [q.id]: "yes" })
                        }
                      >
                        <Check />
                        {selected ? "Accepted" : "Accept"}
                      </button>
                      <button
                        aria-pressed={rejected}
                        onClick={() =>
                          setDecisions({ ...decisions, [q.id]: "no" })
                        }
                      >
                        <X />
                        {rejected ? "Rejected" : "Reject"}
                      </button>
                    </>
                  ) : (
                    <small>Unchanged</small>
                  )}
                </div>
              </article>
            );
          },
        )}
      </div>
      <div className="row wrap ai-foot">
        <small className="grow">Saving a revision clears draft answers.</small>
        <button onClick={close}>Cancel</button>
        <button
          className="primary"
          disabled={!chosen.length || chosen.some((t) => !t.next.prompt.trim())}
          onClick={apply}
        >
          Apply {chosen.length} {chosen.length === 1 ? "change" : "changes"}
        </button>
      </div>
    </>
  );
}
