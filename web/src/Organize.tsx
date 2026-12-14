import { useEffect, useState } from "react";
import { api, type Project, type Spec } from "./types";
import { Modal } from "./AISettings";
type Proposal = {
  id: string;
  kind: "section" | "branch" | "duplicate";
  value: string;
  label: string;
  confidence: number;
};
type Preview = { payload: unknown; next: number | null; size: number };
type Result = { tokens: number; rows: Proposal[] };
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
  const [offset, start] = useState(0);
  const [preview, display] = useState<Preview>();
  const [result, set] = useState<Result>();
  const [selected, choose] = useState<Proposal[]>([]);
  const [busy, run] = useState(false);
  const [error, fail] = useState("");
  const revision = p.revision;
  useEffect(() => {
    let ok = true;
    display(undefined);
    fail("");
    api<Preview>(url, { revision, offset })
      .then((r) => {
        if (ok) display(r);
      })
      .catch((e) => {
        if (ok) fail(e.message);
      });
    return () => {
      ok = false;
    };
  }, [url, revision, offset]);
  async function analyze() {
    run(true);
    fail("");
    try {
      set(await api<Result>(url, { revision, offset, analyze: true }));
    } catch (e) {
      fail((e as Error).message);
    } finally {
      run(false);
    }
  }
  function toggle(r: Proposal) {
    if (selected.includes(r)) {
      choose(selected.filter((s) => s !== r));
      return;
    }
    const uses = (a: Proposal, b: Proposal) =>
      a.kind === "duplicate" &&
      (b.id === a.id ||
        b.value === a.id ||
        (b.value.startsWith(a.id + "_") && b.kind === "branch"));
    choose([...selected.filter((s) => !uses(r, s) && !uses(s, r)), r]);
  }
  function apply() {
    const spec = structuredClone(p.spec);
    for (const r of selected) {
      const q = spec.questions.find((t) => t.id === r.id)!;
      if (r.kind === "section") q.group = r.value;
      if (r.kind === "duplicate") {
        const dest = spec.questions.find((t) => t.id === r.value)!;
        dest.review ||= q.review;
        dest.required ||= q.required;
        for (const b of Object.values(spec.bindings))
          if (b.question === r.id) b.question = r.value;
        spec.questions = spec.questions.filter((t) => t !== q);
      }
      if (r.kind === "branch") {
        const k = r.value.lastIndexOf("_");
        q.when = r.value.slice(0, k);
        q.operator = r.value.endsWith("_unchecked") ? "unchecked" : "checked";
        q.match = "";
      }
    }
    save(spec);
    close();
  }
  return (
    <Modal title="Organize with Jev" close={close}>
      <div className="ai-body workflow">
        <p>
          Look for shared answers, section labels and checkbox follow-ups. This
          sends question text, groups, types and candidate labels to TypeSafe
          using your configured key. No answers or PDF pages are included. Usage
          charges may apply.
        </p>
        {preview && (
          <>
            <h3>
              Questions {offset + 1}–{offset + preview.size} of{" "}
              {p.spec.questions.length}
            </h3>
            <details>
              <summary>Preview data to be sent</summary>
              <pre>{JSON.stringify(preview.payload, null, 2)}</pre>
            </details>
            {!result ? (
              <button disabled={busy} onClick={analyze}>
                {busy ? "Analyzing…" : "Analyze this group"}
              </button>
            ) : (
              <>
                <p>
                  {result.rows.length || "No"} suggestions · {result.tokens}{" "}
                  input tokens. Select changes to include in one revision.
                  Conflicting selections replace each other.
                </p>
                {result.rows.map((r) => (
                  <label key={r.id + r.kind}>
                    <input
                      type="checkbox"
                      checked={selected.includes(r)}
                      onChange={() => toggle(r)}
                    />
                    {p.spec.questions.find((q) => q.id === r.id)?.prompt}
                    <small>
                      {
                        {
                          section: "Section",
                          branch: "Show when",
                          duplicate: "Reuse answer",
                        }[r.kind]
                      }{" "}
                      · {r.label} · {Math.round(r.confidence * 100)}%
                    </small>
                  </label>
                ))}
              </>
            )}
          </>
        )}
        {error && (
          <p role="alert" className="ai-error">
            {error}
          </p>
        )}
      </div>
      <div className="ai-foot row wrap">
        {preview?.next != null && (
          <button
            disabled={busy}
            onClick={() => {
              start(preview.next!);
              set(undefined);
            }}
          >
            Next group
          </button>
        )}
        <div className="grow" />
        <button
          disabled={busy || !selected.length}
          className="primary"
          onClick={apply}
        >
          Apply selected ({selected.length})
        </button>
      </div>
    </Modal>
  );
}
