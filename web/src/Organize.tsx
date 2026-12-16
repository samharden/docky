import { useEffect, useRef, useState } from "react";
import {
  Check,
  GitBranch,
  KeyRound,
  Link2,
  ListTree,
  PlusCircle,
  RotateCw,
  Settings2,
  Sparkles,
} from "lucide-react";
import {
  ApiError,
  api,
  type Project,
  type Question,
  type Spec,
} from "./types";
import { AISettings, Modal, type Usage } from "./AISettings";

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
type PreviewChunk = { offset: number; size: number; payload: unknown };
type Result = { tokens: number; rows: Proposal[] };
type Mode = "preview" | "analyze";

type Session = {
  projectId: string;
  revision: number;
  mode: Mode;
  closed: boolean;
  paused: boolean;
  stale: boolean;
  inFlight: boolean;
  previewAbort: AbortController;
  step: number;
  starts: number[];
  results: Record<number, Result>;
};

const categories = {
  duplicate: { title: "Reuse answers", icon: Link2 },
  screen: { title: "Screening questions", icon: PlusCircle },
  branch: { title: "Conditions", icon: GitBranch },
  section: { title: "Sections", icon: ListTree },
};

function isMissingKeyError(err: unknown) {
  return (
    err instanceof ApiError &&
    err.status === 409 &&
    /api key|ai settings/i.test(err.message)
  );
}

function isStaleRevisionError(err: unknown) {
  return err instanceof ApiError && err.status === 409 && !isMissingKeyError(err);
}

function rangeLabel(offset: number, count: number) {
  const start = offset + 1;
  const end = offset + Math.max(count, 1);
  return start === end
    ? "Question " + start
    : "Questions " + start + "–" + end;
}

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
      if (dest.format === "text" && q.format !== "text") {
        dest.format = q.format;
      }
      if (!dest.preset && !dest.options?.length && (q.preset || q.options?.length)) {
        dest.preset = q.preset;
        dest.options = q.options;
      }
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

export function useOrganizer(p: Project) {
  const url = "projects/" + p.id + "/organize";
  const total = p.spec.questions.length;

  const [mode, setMode] = useState<Mode | null>(null);
  const [previews, setPreviews] = useState<PreviewChunk[]>([]);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [usage, setUsage] = useState<Usage>();
  const [needsKey, setNeedsKey] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [checkingKey, setCheckingKey] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [step, setStep] = useState(0);
  const [results, setResults] = useState<Record<number, Result>>({});
  const [running, setRunning] = useState<number>();
  const [pausing, setPausing] = useState(false);
  const [paused, setPaused] = useState(false);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);

  const sessionRef = useRef<Session | null>(null);
  const inFlightRequestRef = useRef<Promise<unknown> | null>(null);
  const projectRef = useRef({ id: p.id, revision: p.revision });
  projectRef.current = { id: p.id, revision: p.revision };

  function isActive(session: Session) {
    return (
      !session.closed &&
      sessionRef.current === session &&
      projectRef.current.id === session.projectId &&
      projectRef.current.revision === session.revision
    );
  }

  function close() {
    const session = sessionRef.current;
    if (session) {
      session.closed = true;
      session.paused = true;
      session.previewAbort.abort();
      sessionRef.current = null;
    }
    setMode(null);
    setSettingsOpen(false);
    setPreviewLoading(false);
    setCheckingKey(false);
    setPreparing(false);
    setRunning(undefined);
    setPausing(false);
    setPaused(false);
  }

  useEffect(() => {
    const session = sessionRef.current;
    if (!session) return;
    if (session.projectId !== p.id) {
      close();
      return;
    }
    if (session.revision !== p.revision) {
      session.stale = true;
      session.paused = true;
      session.previewAbort.abort();
      setStale(true);
      setPreviewLoading(false);
      setCheckingKey(false);
      setPreparing(false);
      setRunning(undefined);
      setPausing(false);
      setError("A newer revision exists. Reload before continuing.");
    }
  }, [p.id, p.revision]);

  useEffect(
    () => () => {
      const session = sessionRef.current;
      if (session) {
        session.closed = true;
        session.paused = true;
        session.previewAbort.abort();
        sessionRef.current = null;
      }
    },
    [],
  );

  function handleError(session: Session, err: unknown) {
    const message =
      err instanceof Error
        ? err.message
        : "Could not complete that action. Check your entries and try again.";
    if (isMissingKeyError(err)) {
      setNeedsKey(true);
      setUsage((prev) => (prev ? { ...prev, configured: false } : prev));
      setError(message);
      return;
    }
    if (isStaleRevisionError(err)) {
      session.stale = true;
      session.paused = true;
      setStale(true);
      setError(message);
      return;
    }
    setError(message);
  }

  async function runPendingOffsets(session: Session) {
    if (session.inFlight || session.stale || !isActive(session)) return;
    session.inFlight = true;
    session.paused = false;
    setPaused(false);
    setPausing(false);
    setError("");
    try {
      // Allow at most one in-flight analysis request even across close + reopen.
      if (inFlightRequestRef.current) {
        await inFlightRequestRef.current.catch(() => {});
        if (!isActive(session) || session.paused || session.stale) return;
      }
      const pendingOffsets = session.starts.filter(
        (i) => !(i in session.results),
      );
      for (const i of pendingOffsets) {
        if (!isActive(session) || session.paused || session.stale) break;
        if (i in session.results) continue;
        setRunning(i);
        const req = api<Result>(url, {
          revision: session.revision,
          offset: i,
          analyze: true,
        });
        inFlightRequestRef.current = req;
        let result: Result;
        try {
          result = await req;
        } finally {
          if (inFlightRequestRef.current === req) {
            inFlightRequestRef.current = null;
          }
        }
        if (!isActive(session)) return;
        if (!(i in session.results)) {
          session.results[i] = result;
          setResults({ ...session.results });
        }
      }
      if (isActive(session) && session.paused && !session.stale) {
        const remaining = session.starts.some((i) => !(i in session.results));
        if (remaining) setPaused(true);
      }
    } catch (err) {
      if (!isActive(session)) return;
      handleError(session, err);
    } finally {
      session.inFlight = false;
      if (isActive(session)) {
        setRunning(undefined);
        setPausing(false);
      }
    }
  }

  async function beginAnalysis(session: Session) {
    if (session.inFlight || session.stale || !isActive(session)) return;
    setError("");
    setCheckingKey(true);
    try {
      const u = await api<Usage>("jev", undefined, session.previewAbort.signal);
      if (!isActive(session)) return;
      setUsage(u);
      setCheckingKey(false);
      if (!u.configured) {
        setNeedsKey(true);
        return;
      }
      setNeedsKey(false);
    } catch (err) {
      if (!isActive(session)) return;
      setCheckingKey(false);
      handleError(session, err);
      return;
    }

    if (!session.step) {
      setPreparing(true);
      try {
        const first = await api<Preview>(
          url,
          { revision: session.revision, offset: 0 },
          session.previewAbort.signal,
        );
        if (!isActive(session)) return;
        const discovered = first.next ?? first.size;
        if (!discovered) {
          setPreparing(false);
          setError("No questions to organize.");
          return;
        }
        session.step = discovered;
        session.starts = Array.from(
          { length: Math.ceil(total / discovered) },
          (_, idx) => idx * discovered,
        );
        setStep(discovered);
        setPreparing(false);
      } catch (err) {
        if (!isActive(session)) return;
        setPreparing(false);
        handleError(session, err);
        return;
      }
    }

    await runPendingOffsets(session);
  }

  function openPreview() {
    if (!total || sessionRef.current) return;
    const session: Session = {
      projectId: p.id,
      revision: p.revision,
      mode: "preview",
      closed: false,
      paused: false,
      stale: false,
      inFlight: false,
      previewAbort: new AbortController(),
      step: 0,
      starts: [],
      results: {},
    };
    sessionRef.current = session;
    setMode("preview");
    setPreviews([]);
    setPreviewLoading(true);
    setError("");
    setStale(false);

    void (async () => {
      try {
        let next: number | null = 0;
        const loaded: PreviewChunk[] = [];
        while (next !== null) {
          if (!isActive(session)) return;
          const currentOffset: number = next;
          const r: Preview = await api<Preview>(
            url,
            { revision: session.revision, offset: currentOffset },
            session.previewAbort.signal,
          );
          if (!isActive(session)) return;
          loaded.push({
            offset: currentOffset,
            size: r.size,
            payload: r.payload,
          });
          setPreviews([...loaded]);
          next = r.next;
        }
      } catch (err) {
        if (!isActive(session)) return;
        handleError(session, err);
      } finally {
        if (isActive(session)) setPreviewLoading(false);
      }
    })();
  }

  function startAnalyze() {
    // Deliberate click only; guard against double clicks before re-render.
    if (!total || sessionRef.current) return;
    const session: Session = {
      projectId: p.id,
      revision: p.revision,
      mode: "analyze",
      closed: false,
      paused: false,
      stale: false,
      inFlight: false,
      previewAbort: new AbortController(),
      step: 0,
      starts: [],
      results: {},
    };
    sessionRef.current = session;
    setMode("analyze");
    setUsage(undefined);
    setNeedsKey(false);
    setSettingsOpen(false);
    setCheckingKey(true);
    setPreparing(false);
    setStep(0);
    setResults({});
    setRunning(undefined);
    setPausing(false);
    setPaused(false);
    setError("");
    setStale(false);

    void beginAnalysis(session);
  }

  function pause() {
    const session = sessionRef.current;
    if (!session || !session.inFlight) return;
    session.paused = true;
    setPausing(true);
  }

  function resume() {
    const session = sessionRef.current;
    if (!session || session.mode !== "analyze" || session.inFlight || session.stale)
      return;
    if (!session.step) {
      void beginAnalysis(session);
      return;
    }
    void runPendingOffsets(session);
  }

  function startAfterKey() {
    const session = sessionRef.current;
    if (!session || session.mode !== "analyze" || session.inFlight || session.stale)
      return;
    void beginAnalysis(session);
  }

  return {
    mode,
    previews,
    previewLoading,
    usage,
    setUsage,
    needsKey,
    settingsOpen,
    setSettingsOpen,
    checkingKey,
    preparing,
    step,
    results,
    running,
    pausing,
    paused,
    error,
    stale,
    openPreview,
    startAnalyze,
    pause,
    resume,
    startAfterKey,
    close,
  };
}

export type OrganizerState = ReturnType<typeof useOrganizer>;

export function Organize({
  p,
  save,
  organizer,
}: {
  p: Project;
  save: (s: Spec) => void;
  organizer: OrganizerState;
}) {
  const { spec } = p;
  const total = spec.questions.length;
  const [selected, choose] = useState<Proposal[]>([]);
  const [labels, edit] = useState<Record<string, string>>({});
  const [filter, show] = useState<Proposal["kind"] | "all">("all");

  if (!organizer.mode) return null;

  if (organizer.mode === "preview") {
    return (
      <Modal title="Preview data to be sent" wide close={organizer.close}>
        <div className="ai-body organize">
          <p>
            Review every outbound payload for all {total}{" "}
            {total === 1 ? "question" : "questions"}
            {p.parts?.length
              ? " across all " + p.parts.length + " documents in this packet"
              : ""}
            . This preview stays local and sends nothing to TypeSafe.
          </p>
          <p>
            TypeSafe receives prompts, groups, field labels, page numbers, types
            and candidate rules. No answers, submissions, PDF pages or secrets
            are included. Check labels for private information before running
            analysis.
          </p>
          {organizer.error && (
            <p role="alert" className="ai-error">
              {organizer.error}
              {organizer.stale && " Reload the interview to preview the latest revision."}
            </p>
          )}
          {organizer.previewLoading && !organizer.previews.length && (
            <p>Loading outbound payloads…</p>
          )}
          <div className="org-preview-list">
            {organizer.previews.map((chunk, index) => (
              <details key={chunk.offset} className="org-preview-item">
                <summary>
                  Request {index + 1} · {rangeLabel(chunk.offset, chunk.size)} (
                  {chunk.size} {chunk.size === 1 ? "question" : "questions"})
                </summary>
                <pre>{JSON.stringify(chunk.payload, null, 2)}</pre>
              </details>
            ))}
          </div>
          {organizer.previewLoading && organizer.previews.length > 0 && (
            <p>Loading remaining payloads…</p>
          )}
        </div>
        <div className="ai-foot row wrap">
          <small>
            {organizer.previewLoading
              ? "Preparing local preview…"
              : organizer.previews.length +
                " outbound " +
                (organizer.previews.length === 1 ? "request" : "requests") +
                " · " +
                total +
                (total === 1 ? " question" : " questions") +
                " · Local preview only"}
          </small>
          <div className="grow" />
          {organizer.stale && (
            <button
              type="button"
              className="primary"
              onClick={() => window.location.reload()}
            >
              <RotateCw size={16} />
              Reload
            </button>
          )}
          <button type="button" onClick={organizer.close}>
            Close
          </button>
        </div>
      </Modal>
    );
  }

  const {
    step,
    results,
    running,
    pausing,
    paused,
    error,
    stale,
    needsKey,
    usage,
    checkingKey,
    preparing,
    settingsOpen,
    setSettingsOpen,
    setUsage,
  } = organizer;

  const busy = running !== undefined;
  const starts = step
    ? Array.from({ length: Math.ceil(total / step) }, (_, i) => i * step)
    : [];
  const pending = starts.filter((i) => !results[i]);
  const done = starts
    .filter((i) => results[i])
    .reduce((n, i) => n + Math.min(step, total - i), 0);
  const rows = starts.flatMap((i) => results[i]?.rows ?? []);
  const tokens = Object.values(results).reduce((n, r) => n + r.tokens, 0);
  const questions = new Map(spec.questions.map((q) => [q.id, q]));
  const linked = new Map<string, string[]>();
  for (const f of p.fields) {
    const id = spec.bindings[f.id].question;
    if (!linked.has(id)) linked.set(id, []);
    linked.get(id)!.push("p. " + f.page + " · " + f.label);
  }
  const categoryOrder: Record<Proposal["kind"], number> = {
    duplicate: 0,
    screen: 1,
    branch: 2,
    section: 3,
  };
  const groups = new Map<string, Proposal[]>();
  for (const r of rows) {
    if (!questions.has(r.id)) continue;
    const key = r.kind === "screen" || r.kind === "duplicate" ? r.value : r.id;
    const id = r.kind + "/" + key;
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id)!.push(r);
  }
  const orderedGroups = [...groups.entries()].sort(([, a], [, b]) => {
    const kindDiff = categoryOrder[a[0].kind] - categoryOrder[b[0].kind];
    if (kindDiff) return kindDiff;
    const maxA = Math.max(...a.map((r) => r.confidence));
    const maxB = Math.max(...b.map((r) => r.confidence));
    return maxB - maxA;
  });
  const added = new Set(
    selected.filter((r) => r.kind === "screen").map((r) => r.value),
  );
  const after =
    total + added.size - selected.filter((r) => r.kind === "duplicate").length;
  const invalid =
    Array.from(added).some((k) => labels[k]?.trim() === "") || after > 600;
  const complete = done === total && total > 0 && !busy && !pending.length;

  return (
    <Modal title="Organize with Jev" wide close={organizer.close}>
      {settingsOpen && (
        <AISettings
          close={() => setSettingsOpen(false)}
          changed={(u) => setUsage(u)}
        />
      )}
      <div className="ai-body organize">
        <div className="org-summary">
          <div>
            <strong>{p.fields.length}</strong> {p.word ? "Word" : "PDF"} fields
          </div>
          <div>
            <strong>{total}</strong> Questions now
          </div>
          <div>
            <strong>{after}</strong> After selection
          </div>
        </div>

        {checkingKey && (
          <p className="org-note">Checking AI settings…</p>
        )}

        {needsKey && !checkingKey && (
          <div className="org-key-prompt">
            <div className="row">
              <span className="doc-icon">
                <KeyRound />
              </span>
              <div className="grow">
                <h3>
                  {usage?.configured
                    ? "TypeSafe API key ready"
                    : "TypeSafe API key required"}
                </h3>
                <p>
                  {usage?.configured
                    ? "Your key is saved. Click Organize with Jev below to start analyzing all " +
                      total +
                      (total === 1 ? " question." : " questions.")
                    : "Configure a TypeSafe API key in AI settings before organizing this interview. After saving your key, click Organize with Jev again to start."}
                </p>
              </div>
            </div>
          </div>
        )}

        {!needsKey && !checkingKey && (preparing || busy || done > 0) && (
          <div className="org-status">
            <div className="row wrap">
              <b role="status">
                {done} of {total}{" "}
                {total === 1 ? "question" : "questions"} analyzed
              </b>
              <span className="grow" />
              <small>{tokens.toLocaleString()} input tokens</small>
            </div>
            <progress
              aria-label="Questions analyzed"
              max={total}
              value={done}
            />
            {busy && running !== undefined && (
              <small className="org-running-note">
                Analyzing{" "}
                {rangeLabel(running, Math.min(step, total - running))}… Closing
                stops future requests, but an in-flight call to TypeSafe may
                still incur a charge.
              </small>
            )}
            {preparing && !busy && (
              <small className="org-running-note">
                Preparing {total} {total === 1 ? "question" : "questions"}…
              </small>
            )}
            {paused && !busy && !error && !stale && pending.length > 0 && (
              <small className="org-running-note">
                Paused. Completed suggestions are retained while this dialog
                stays open. Choose Resume to finish the remaining{" "}
                {total - done}{" "}
                {total - done === 1 ? "question" : "questions"}.
              </small>
            )}
          </div>
        )}

        {error && (
          <p role="alert" className="ai-error">
            {error}{" "}
            {stale
              ? "Analysis stopped. Reload the interview before organizing or saving."
              : done > 0 && !needsKey
                ? "Completed suggestions are still available. Choose Resume to retry unfinished questions."
                : ""}
          </p>
        )}

        {!busy &&
          !needsKey &&
          !stale &&
          done > 0 &&
          (groups.size === 0 ? (
            <p className="org-empty">
              {complete
                ? "No changes suggested for this interview."
                : "No changes suggested for the questions analyzed so far."}
            </p>
          ) : (
            <>
              <div className="org-filters">
                <button
                  type="button"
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
                      type="button"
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
              {orderedGroups.map(([key, group]) => {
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
                      const q = questions.get(r.id);
                      if (!q) return null;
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
        {invalid && !stale && (
          <p role="alert" className="ai-error">
            Enter a label for each selected screen and keep the interview within
            600 questions.
          </p>
        )}
      </div>
      <div className="ai-foot row wrap">
        <small>
          {stale
            ? "Reload required"
            : needsKey
              ? usage?.configured
                ? "Key saved · Click Organize with Jev to start"
                : "TypeSafe API key required"
              : selected.length
                ? selected.length + " selected · One new revision"
                : busy
                  ? done + " of " + total + " analyzed"
                  : complete
                    ? "Nothing saved until you apply"
                    : pending.length && step
                      ? total - done + " remaining"
                      : checkingKey || preparing
                        ? "Preparing analysis…"
                        : "Ready"}
        </small>
        <div className="grow" />
        {stale ? (
          <>
            <button type="button" onClick={organizer.close}>
              Close
            </button>
            <button
              type="button"
              className="primary"
              onClick={() => window.location.reload()}
            >
              <RotateCw size={16} />
              Reload
            </button>
          </>
        ) : needsKey ? (
          <>
            <button type="button" onClick={organizer.close}>
              Close
            </button>
            {usage?.configured ? (
              <button
                type="button"
                className="primary"
                onClick={organizer.startAfterKey}
              >
                <Sparkles size={16} />
                Organize with Jev
              </button>
            ) : (
              <button
                type="button"
                className="primary"
                onClick={() => setSettingsOpen(true)}
              >
                <Settings2 size={16} />
                Open AI settings
              </button>
            )}
          </>
        ) : busy ? (
          <>
            <button type="button" onClick={organizer.close}>
              Close
            </button>
            <button
              type="button"
              disabled={pausing}
              onClick={organizer.pause}
            >
              {pausing ? "Pausing…" : "Pause"}
            </button>
          </>
        ) : (
          <>
            <button type="button" onClick={organizer.close}>
              {complete && !selected.length ? "Done" : "Close"}
            </button>
            {!!pending.length && !preparing && !checkingKey && step > 0 && (
              <button
                type="button"
                className={selected.length ? "" : "primary"}
                onClick={organizer.resume}
              >
                <Sparkles size={16} />
                {done ? "Resume" : "Retry"}
              </button>
            )}
            {error && !step && !preparing && !checkingKey && (
              <button
                type="button"
                className="primary"
                onClick={organizer.resume}
              >
                Try again
              </button>
            )}
            {!!selected.length && (
              <button
                type="button"
                className="primary"
                disabled={invalid}
                onClick={() => {
                  const nextSpec = applySuggestions(spec, selected, labels);
                  organizer.close();
                  save(nextSpec);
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
