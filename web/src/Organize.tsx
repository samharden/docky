import { useEffect, useRef, useState } from "react";
import {
  Check,
  GitBranch,
  Link2,
  ListTree,
  PlusCircle,
  Sparkles,
} from "lucide-react";
import { api, type Project, type Question, type Spec } from "./types";
import { Modal } from "./AISettings";

type Proposal = {
  id: string;
  kind: "section" | "branch" | "duplicate" | "screen";
  value: string;
  label: string;
  confidence: number;
  operator?: Question["operator"];
  match?: string;
};
type Preview = { payload: unknown; next: number | null; size: number };
type Result = { tokens: number; rows: Proposal[] };
const categories = {
  duplicate: { title: "Reuse answers", icon: Link2 },
  screen: { title: "Screening questions", icon: PlusCircle },
  branch: { title: "Conditions", icon: GitBranch },
  section: { title: "Sections", icon: ListTree },
};

// Never remove a question another selection still needs or silently make a
// shared answer conditional. A section change can accompany a visibility rule.
function conflicts(a: Proposal, b: Proposal) {
  if (a.kind !== "duplicate") return false;
  return (
    b.id === a.id ||
    (b.kind !== "section" && b.id === a.value) ||
    ((b.kind === "duplicate" || b.kind === "branch") && b.value === a.id)
  );
}

function applySuggestions(
  original: Spec,
  selected: Proposal[],
  labels: Record<string, string>,
) {
  const spec = structuredClone(original);
  const byId = new Map(spec.questions.map((q) => [q.id, q]));
  const screens = new Map<string, Question>();
  // The first selected dependent in interview order sets the screen's location.
  const changes = new Map(
    selected.filter((r) => r.kind !== "section").map((r) => [r.id, r]),
  );
  for (const r of selected) {
    if (r.kind === "section") byId.get(r.id)!.group = r.value;
  }
  spec.questions = spec.questions.flatMap((q) => {
    const r = changes.get(q.id);
    if (!r) return [q];
    if (r.kind === "duplicate") {
      const dest = byId.get(r.value)!;
      dest.review ||= q.review;
      dest.required ||= q.required;
      for (const b of Object.values(spec.bindings))
        if (b.question === q.id) b.question = dest.id;
      return [];
    }
    if (r.kind === "screen") {
      const existing = screens.get(r.value);
      const screen: Question = existing ?? {
        id: "q_" + crypto.randomUUID().replaceAll("-", ""),
        prompt: (labels[r.value] ?? r.label).trim(),
        group: q.group,
        type: "check",
        format: "text",
        when: "",
        required: false,
        review: false,
      };
      screens.set(r.value, screen);
      q.when = screen.id;
      q.operator = "checked";
      q.match = "";
      return existing ? [q] : [screen, q];
    }
    q.when = r.value;
    q.operator = r.operator;
    q.match = r.match ?? "";
    return [q];
  });
  return spec;
}

export function Organize({
  p,
  save,
  close,
}: {
  p: Project;
  save: (s: Spec) => void;
  close: () => void;
}) {
  const url = "projects/" + p.id + "/organize";
  const { revision, spec } = p;
  const total = spec.questions.length;
  const [offset, setOffset] = useState(0);
  const [step, setStep] = useState(0);
  const [preview, display] = useState<Preview>();
  const [results, setResults] = useState<Record<number, Result>>({});
  const [selected, choose] = useState<Proposal[]>([]);
  const [labels, edit] = useState<Record<string, string>>({});
  const [filter, show] = useState<Proposal["kind"] | "all">("all");
  const [running, setRunning] = useState<number>();
  const [pausing, setPausing] = useState(false);
  const [error, fail] = useState("");
  const pause = useRef(false);
  const busy = running !== undefined;
  useEffect(
    () => () => {
      pause.current = true;
    },
    [],
  );
  useEffect(() => {
    const request = new AbortController();
    display(undefined);
    api<Preview>(url, { revision, offset }, request.signal)
      .then((r) => {
        if (request.signal.aborted) return;
        if (!offset) setStep(r.next ?? r.size);
        display(r);
      })
      .catch((e) => {
        if (!request.signal.aborted) fail(e.message);
      });
    return () => request.abort();
  }, [url, revision, offset]);

  const starts = step
    ? Array.from({ length: Math.ceil(total / step) }, (_, i) => i * step)
    : [];
  const pending = starts.filter((i) => !results[i]);
  const done = starts
    .filter((i) => results[i])
    .reduce((n, i) => n + Math.min(step, total - i), 0);
  const rows = Object.values(results).flatMap((r) => r.rows);
  const tokens = Object.values(results).reduce((n, r) => n + r.tokens, 0);
  const questions = new Map(spec.questions.map((q) => [q.id, q]));
  const linked = new Map<string, string[]>();
  for (const f of p.fields) {
    const id = spec.bindings[f.id].question;
    if (!linked.has(id)) linked.set(id, []);
    linked.get(id)!.push("p. " + f.page + " · " + f.label);
  }
  const groups = new Map<string, Proposal[]>();
  for (const r of rows) {
    const key = r.kind === "screen" || r.kind === "duplicate" ? r.value : r.id;
    const id = r.kind + "/" + key;
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id)!.push(r);
  }
  const added = new Set(
    selected.filter((r) => r.kind === "screen").map((r) => r.value),
  );
  const after =
    total + added.size - selected.filter((r) => r.kind === "duplicate").length;
  const invalid =
    Array.from(added).some((k) => labels[k]?.trim() === "") || after > 600;
  function range(i: number) {
    return i + 1 + "–" + Math.min(i + step, total);
  }
  async function analyze(offsets: number[]) {
    if (busy) return;
    fail("");
    pause.current = false;
    setPausing(false);
    try {
      for (const i of offsets) {
        if (pause.current) break;
        setRunning(i);
        const result = await api<Result>(url, {
          revision,
          offset: i,
          analyze: true,
        });
        setResults((prev) => ({ ...prev, [i]: result }));
      }
    } catch (e) {
      fail((e as Error).message);
    } finally {
      setRunning(undefined);
      setPausing(false);
    }
  }

  return (
    <Modal
      title="Organize with Jev"
      wide
      close={() => {
        pause.current = true;
        close();
      }}
    >
      <div className="ai-body organize">
        <div className="org-summary">
          <div>
            <strong>{p.fields.length}</strong> PDF fields
          </div>
          <div>
            <strong>{total}</strong> Questions now
          </div>
          <div>
            <strong>{after}</strong> After selection
          </div>
        </div>
        {!done && !busy && (
          <>
            <h3>Ask once, fill every matching field</h3>
            <p>
              Review repeated answers, conditional follow-ups, new screening
              questions and sections across{" "}
              {p.parts?.length
                ? "all " + p.parts.length + " documents in this packet"
                : "the entire interview"}
              . You decide what to apply.
            </p>
            <p>
              TypeSafe receives prompts, groups, field labels, page numbers,
              types and candidate rules. No answers or PDF pages are sent. Check
              labels for private information first. Usage charges may apply.
            </p>
          </>
        )}
        {!!pending.length && !busy && (
          <details className="org-preview">
            <summary>Preview data to be sent</summary>
            <div className="row wrap">
              <select
                aria-label="Preview question group"
                value={offset}
                onChange={(e) => setOffset(Number(e.target.value))}
              >
                {starts.map((i) => (
                  <option key={i} value={i}>
                    Questions {range(i)}
                    {results[i] ? " · analyzed" : ""}
                  </option>
                ))}
              </select>
              <button
                disabled={!preview || !!results[offset]}
                onClick={() => analyze([offset])}
              >
                Analyze this group
              </button>
            </div>
            <pre>
              {preview
                ? JSON.stringify(preview.payload, null, 2)
                : "Loading preview…"}
            </pre>
          </details>
        )}
        {error && (
          <p role="alert" className="ai-error">
            {error} {done > 0 && "Completed groups are still available."}
          </p>
        )}
        {(busy || done > 0) && (
          <div role="status" className="org-status">
            <div className="row wrap">
              <b>
                {busy
                  ? "Analyzing questions " + range(running)
                  : done + " of " + total + " questions analyzed"}
              </b>
              <span className="grow" />
              <small>{tokens.toLocaleString()} input tokens</small>
            </div>
            <progress max={total} value={done} />
          </div>
        )}
        {!busy &&
          done > 0 &&
          (rows.length === 0 ? (
            <p>No changes suggested for the questions reviewed.</p>
          ) : (
            <>
              <div className="org-filters">
                <button
                  aria-pressed={filter === "all"}
                  onClick={() => show("all")}
                >
                  All ({groups.size})
                </button>
                {(Object.keys(categories) as Proposal["kind"][]).map((kind) => {
                  const count = [...groups.values()].filter(
                    (g) => g[0].kind === kind,
                  ).length;
                  return count ? (
                    <button
                      key={kind}
                      aria-pressed={filter === kind}
                      onClick={() => show(kind)}
                    >
                      {categories[kind].title} ({count})
                    </button>
                  ) : null;
                })}
              </div>
              <p>
                Check each suggestion before saving. Hidden answers are cleared.
                A shared answer fills every linked field and keeps any required
                setting.
              </p>
              {[...groups].map(([key, group]) => {
                const first = group[0];
                if (filter !== "all" && filter !== first.kind) return null;
                const { icon: Icon, title } = categories[first.kind];
                const screen = first.kind === "screen";
                const reuse = first.kind === "duplicate";
                return (
                  <section key={key} className="org-card">
                    <div className="org-kind">
                      <Icon size={16} />
                      {screen ? "New screening question" : title}
                    </div>
                    {reuse && (
                      <>
                        <div className="org-action">
                          Ask once · <b>{questions.get(first.value)?.prompt}</b>
                        </div>
                        <small>{linked.get(first.value)?.join(" · ")}</small>
                      </>
                    )}
                    {screen && (
                      <>
                        <input
                          aria-label="Screening question label"
                          maxLength={200}
                          value={labels[first.value] ?? first.label}
                          onChange={(e) =>
                            edit({ ...labels, [first.value]: e.target.value })
                          }
                        />
                        <small>
                          Interview only · Show selected fields when checked
                        </small>
                      </>
                    )}
                    {group.map((r) => {
                      const q = questions.get(r.id)!;
                      const blocked = selected.some(
                        (s) => conflicts(r, s) || conflicts(s, r),
                      );
                      const checked = selected.includes(r);
                      return (
                        <label className="org-option" key={r.id}>
                          <input
                            type="checkbox"
                            aria-label={
                              reuse
                                ? q.prompt + " · Reuse answer from " + r.label
                                : undefined
                            }
                            disabled={blocked && !checked}
                            checked={checked}
                            onChange={() =>
                              choose(
                                checked
                                  ? selected.filter((s) => s !== r)
                                  : [...selected, r],
                              )
                            }
                          />
                          <span>
                            <b>{q.prompt}</b>
                            <small>
                              {q.group} ·{" "}
                              {linked.get(q.id)?.join(" · ") ||
                                "Interview only"}
                            </small>
                            {!screen && !reuse && (
                              <span className="org-action">
                                {r.kind === "branch"
                                  ? "Show when "
                                  : "Move to "}
                                {r.label}
                              </span>
                            )}
                            {blocked && !checked && (
                              <small>
                                Uncheck the conflicting suggestion to use this
                                one.
                              </small>
                            )}
                          </span>
                          <small>
                            {Math.round(r.confidence * 100)}% confidence
                          </small>
                        </label>
                      );
                    })}
                  </section>
                );
              })}
            </>
          ))}
        {invalid && (
          <p role="alert" className="ai-error">
            Enter a label for each selected screen and keep the interview within
            600 questions.
          </p>
        )}
      </div>
      <div className="ai-foot row wrap">
        <small>
          {selected.length
            ? selected.length + " selected · One new revision"
            : step
              ? pending.length + " of " + starts.length + " groups remaining"
              : "Preparing review…"}
        </small>
        <div className="grow" />
        {busy ? (
          <button
            disabled={pausing}
            onClick={() => {
              pause.current = true;
              setPausing(true);
            }}
          >
            {pausing ? "Pausing…" : "Pause after this group"}
          </button>
        ) : (
          <>
            {!!pending.length && (
              <button
                className={selected.length ? "" : "primary"}
                onClick={() => analyze(pending)}
              >
                <Sparkles size={16} />
                {done ? "Analyze remaining" : "Analyze entire interview"}
              </button>
            )}
            {done === total && !selected.length && (
              <button onClick={close}>Done</button>
            )}
            {!!selected.length && (
              <button
                className="primary"
                disabled={invalid}
                onClick={() => {
                  save(applySuggestions(spec, selected, labels));
                  close();
                }}
              >
                <Check size={16} />
                Apply selected ({selected.length})
              </button>
            )}
          </>
        )}
      </div>
    </Modal>
  );
}
