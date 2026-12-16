import { useState } from "react";
import { api, type Project, type Question, type Workspace } from "./types";

type Plan = { questions: Question[]; offers: Record<string, string[]> };
export function PacketBuilder({
  w,
  open,
  back,
}: {
  w: Workspace;
  open: (p: Project) => void;
  back: () => void;
}) {
  const docs = w.documents.filter((d) => d.fields && !d.packet && !d.word);
  const [name, setName] = useState((w.name + " packet").slice(0, 72));
  const [selection, setSelection] = useState<Record<string, string>>({});
  const [plan, setPlan] = useState<Plan>();
  const [merge, setMerge] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const members = docs.flatMap((d) =>
    d.interviews
      .filter((i) => i.id === selection[d.id])
      .map((i) => ({ id: i.id, revision: i.rev })),
  );
  const base = "workspaces/" + w.id + "/packet/";
  const map = new Map(plan?.questions.map((q) => [q.id, q]));
  async function proceed() {
    setBusy(true);
    setError("");
    try {
      if (plan)
        open(await api<Project>(base + "create", { name, members, merge }));
      else {
        const next = await api<Plan>(base + "plan", { name, members });
        const matches: Record<string, string> = {};
        for (const q of next.questions) {
          const target = next.offers[q.id]?.find(
            (id) =>
              !matches[id] &&
              next.questions.find((o) => o.id === id)?.prompt.toLowerCase() ===
                q.prompt.toLowerCase(),
          );
          if (target) matches[q.id] = target;
        }
        setMerge(matches);
        setPlan(next);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <div className="ai-body workflow">
        <h2>{plan ? "Review shared answers" : "Build a packet"}</h2>
        {!plan ? (
          <>
            <p>
              Choose one interview per PDF in project order. The packet gets its
              own mapping and share link. Later edits to the originals won’t
              change it.
            </p>
            <label>
              Packet name
              <input
                value={name}
                maxLength={72}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            {docs.map((d) => (
              <label key={d.id}>
                {d.name}
                <select
                  value={selection[d.id] || ""}
                  onChange={(e) =>
                    setSelection({ ...selection, [d.id]: e.target.value })
                  }
                >
                  <option value="">Skip this PDF</option>
                  {d.interviews.map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.name} · r{i.rev}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </>
        ) : (
          <>
            <p>
              Identical prompts are matched automatically. Check that they refer
              to the same person. Each shared answer fills both documents.
              Branching questions stay separate.
            </p>
            {plan.questions
              .filter((q) => plan.offers[q.id]?.length)
              .map((q) => (
                <label key={q.id}>
                  <small>{q.group}</small> {q.prompt}
                  <select
                    value={merge[q.id] || ""}
                    onChange={(e) => {
                      const next = { ...merge };
                      delete next[q.id];
                      if (e.target.value) {
                        next[q.id] = e.target.value;
                        for (const id in next)
                          if (next[id] === q.id) next[id] = e.target.value;
                      }
                      setMerge(next);
                    }}
                  >
                    <option value="">Ask separately</option>
                    {plan.offers[q.id]
                      .filter((id) => !merge[id])
                      .map((id) => (
                        <option key={id} value={id}>
                          Reuse · {map.get(id)?.group} · {map.get(id)?.prompt}
                        </option>
                      ))}
                  </select>
                </label>
              ))}
            {!Object.keys(plan.offers).length && (
              <p>No compatible questions to combine.</p>
            )}
          </>
        )}
      </div>
      <div className="ai-foot">
        {error && (
          <p role="alert" className="ai-error">
            {error}
          </p>
        )}
        <div className="row wrap">
          <button
            disabled={busy}
            onClick={() => {
              setError("");
              if (plan) setPlan(undefined);
              else back();
            }}
          >
            Back
          </button>
          <span className="grow">
            {members.length} PDFs
            {plan
              ? " · " +
                (plan.questions.length - Object.keys(merge).length) +
                " questions"
              : ""}
          </span>
          <button
            className="primary"
            disabled={busy || !name.trim() || members.length < 2}
            onClick={proceed}
          >
            {busy ? "Preparing…" : plan ? "Create packet" : "Review matches"}
          </button>
        </div>
      </div>
    </>
  );
}
