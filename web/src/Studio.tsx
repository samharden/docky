import { WordTemplate } from "./WordTemplate";
import { WordEditor, type WordSaveReconciliation } from "./WordEditor";
import { Modal } from "./AISettings";
import {
  checkWordReviseOperation,
  restoreProjectRevision,
  reviseWordProject,
} from "./ProjectFiles";
import { SignOut } from "./OwnerGate";
import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  Share2,
  FolderOpen,
  ChevronDown,
  ArrowLeft,
  Check,
  ChevronRight,
  ChevronLeft,
  Scan,
  Minus,
  Plus,
  History,
  Undo2,
  Workflow,
  ListChecks,
  PackageOpen,
  MessagesSquare,
  FileDown,
  FileEdit,
  AlertTriangle,
  ArrowRight,
  CircleCheck,
  RotateCcw,
  Play,
  FlaskConical,
  LoaderCircle,
} from "lucide-react";
import {
  ApiError,
  api,
  compile,
  initialize,
  locations,
  show,
  type InterviewSession,
  type Answers,
  type Scenario,
  type Field,
  type HistoryEntry,
  type Output,
  type Project,
  type Placement,
  type Question,
  type Report,
  type Spec,
  type WordEditIntent,
  type WordPreviewBlock,
  type WordPreviewRun,
} from "./types";
import {
  parseWordForEditing,
  type WordDocModel,
} from "./word";
import {
  cssFontFamily,
  DEFAULT_WORD_FONT,
  DEFAULT_WORD_FONT_SIZE,
} from "./wordFonts";
import { useLivePreview } from "./useLivePreview";
import { FieldDesigner } from "./FieldDesigner";
import { Share } from "./Share";
import { Mapper } from "./Mapper";
import { questionOptions, usePresets } from "./presets";

const tabs = [
  ["Map fields", Workflow],
  ["Interview", MessagesSquare],
  ["Tests", ListChecks],
  ["Export", PackageOpen],
] as const;
type Props = {
  initial: Project;
  open: (p: Project) => void;
  manage: () => void;
  sessions: Map<string, InterviewSession>;
  run: (message: string, fn: () => Promise<void>) => Promise<void>;
  brand: ReactNode;
};
export function Studio(props: Props) {
  if (!props.initial.fields.length)
    return <FieldDesigner {...props} p={props.initial} />;
  return <InterviewStudio {...props} />;
}
function InterviewStudio({
  initial,
  run,
  brand,
  manage,
  sessions,
  open,
}: Props) {
  const [placing, setPlacing] = useState<{
    original: Project;
    focus: number;
  }>();
  const [destination, setDestination] = useState("");
  const [p, setP] = useState(initial);
  const presets = usePresets();
  const stored = sessions.get(initial.id);
  const session = stored?.revision === initial.revision ? stored : undefined;
  const [tab, setTab] = useState(session?.tab ?? 0);
  const [page, setPage] = useState(
    session?.page ??
      initial.fields.find((f) => f.id === (initial.florida ? "f4" : "f0"))
        ?.page ??
      1,
  );
  const [zoom, setZoom] = useState(100);
  const [selected, setSelected] = useState(
    initial.florida ? "q4" : (initial.spec.questions[0]?.id ?? ""),
  );
  const [sharing, setSharing] = useState(false);
  const [history, setHistory] = useState(false);

  const [result, setResult] = useState<Output | undefined>(session?.result);
  const [word, setWord] = useState(false);
  const [review, setReview] = useState(session?.review ?? false);
  const [sample, setSample] = useState(0);
  const [reviewer, setReviewer] = useState("");
  const [editing, setEditing] = useState(false);
  const [creating, setCreating] = useState(false);
  const [preview, setPreview] = useState(false);
  const [editingDoc, setEditingDoc] = useState(false);
  const [docDirty, setDocDirty] = useState(false);
  const [pendingLeave, setPendingLeave] = useState<(() => void) | null>(null);
  const [docLoad, setDocLoad] = useState<
    | { status: "idle" }
    | { status: "loading" }
    | { status: "error"; message: string }
    | {
        status: "unsupported";
        reasons: string[];
        simplified: WordDocModel;
      }
    | {
        status: "ready";
        doc: WordDocModel;
        warnings: string[];
        intent: WordEditIntent;
      }
  >({ status: "idle" });
  const [docReload, setDocReload] = useState(0);
  const [restoreCopy, setRestoreCopy] = useState<{
    entry: HistoryEntry;
    name: string;
    error: string;
  } | null>(null);
  const stateGenRef = useRef(0);
  const lostSaveRef = useRef<{
    operationId: string;
    fingerprint: string;
    bootId?: string;
    mode: "replace" | "copy";
    copyName: string;
    baseRevision: number;
    intent: WordEditIntent;
  } | null>(null);
  const [saveReconciliation, setSaveReconciliation] =
    useState<WordSaveReconciliation | null>(null);
  const currentProjectRef = useRef({ id: p.id, revision: p.revision });
  currentProjectRef.current = { id: p.id, revision: p.revision };
  const [trackedRevKey, setTrackedRevKey] = useState(`${p.id}:${p.revision}`);
  const revKey = `${p.id}:${p.revision}`;
  if (trackedRevKey !== revKey) {
    setTrackedRevKey(revKey);
    setResult(undefined);
    setReview(false);
    setSample(0);
    setReviewer("");
  }
  const url = "projects/" + p.id;
  const spec = p.spec;
  const formatName = p.word ? "Word" : "PDF";
  const output =
    tab === 1 ? result : tab >= 2 ? p.report?.cases[sample] : undefined;
  const live = tab === 1 && !result && !p.blockers.length;
  const draft = useLivePreview(p, live, page, setPage, session);
  const { answers } = draft;
  useEffect(() => {
    if (draft.revKey !== revKey) return;
    sessions.set(p.id, {
      revision: p.revision,
      answers,
      touched: [...draft.touched],
      today: draft.state.today,
      tab,
      page,
      review,
      result,
    });
  }, [
    sessions,
    p.id,
    p.revision,
    revKey,
    draft.revKey,
    answers,
    draft.touched,
    draft.state.today,
    tab,
    page,
    review,
    result,
  ]);
  const fields = (key: string) =>
    p.fields.filter((f) => spec.bindings[f.id].question === key);
  const optionsFor = (q: Question) => questionOptions(q, fields(q.id), presets);
  function select(key: string, field?: Field) {
    setSelected(key);
    const target = field || fields(key)[0];
    setDestination(target?.id ?? "");
    if (target) {
      setPage(target.page);
      const id = target.locationId ?? target.id + "-0";
      requestAnimationFrame(() =>
        document
          .getElementById(id)
          ?.scrollIntoView({ block: "nearest", inline: "nearest" }),
      );
    }
    setPreview(false);
  }
  function changePage(i: number) {
    setPage(i);
    document.querySelector(".canvas")?.scrollTo(0, 0);
  }
  useEffect(() => {
    document.querySelector(".canvas")?.scrollTo(0, 0);
  }, [page, output?.pdf]);
  useEffect(() => {
    if (!editingDoc || !p.word) return;
    let cancelled = false;
    setDocLoad({ status: "loading" });
    setDocDirty(false);
    lostSaveRef.current = null;
    setSaveReconciliation(null);
    (async () => {
      try {
        const fresh = await api<Project>(url);
        if (cancelled) return;
        const res = await fetch(
          "/api/" + url + "/pdf/source?revision=" + fresh.revision,
        );
        if (res.status === 401) {
          window.dispatchEvent(new Event("docky:expired"));
          throw Error("Sign in to Docky.");
        }
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw Error(
            typeof err.detail === "string"
              ? err.detail
              : "Could not load the Word document.",
          );
        }
        const bytes = new Uint8Array(await res.arrayBuffer());
        if (globalThis.crypto?.subtle && fresh.hash) {
          const digest = await globalThis.crypto.subtle.digest(
            "SHA-256",
            new Uint8Array(bytes),
          );
          const actualHash = Array.from(new Uint8Array(digest))
            .map((b) => b.toString(16).padStart(2, "0"))
            .join("");
          if (actualHash !== fresh.hash) {
            throw Error(
              "The Word document changed while loading. Retry to load the latest revision.",
            );
          }
        }
        const parsed = parseWordForEditing(bytes);
        if (cancelled) return;
        const prev = currentProjectRef.current;
        if (fresh.id !== prev.id || fresh.revision !== prev.revision) {
          applyProjectState(fresh, true);
        } else {
          setP(fresh);
        }
        if (parsed.editable) {
          setDocLoad({
            status: "ready",
            doc: parsed.doc,
            warnings: parsed.warnings,
            intent: "original",
          });
        } else {
          setDocLoad({
            status: "unsupported",
            reasons: parsed.reasons,
            simplified: parsed.simplified,
          });
        }
      } catch (e) {
        if (!cancelled) {
          setDocLoad({
            status: "error",
            message: (e as Error).message,
          });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [editingDoc, p.word, url, docReload]);
  function leaveDocEdit(next: () => void) {
    if (editingDoc && docDirty) {
      setPendingLeave(() => next);
      return;
    }
    setEditingDoc(false);
    setDocDirty(false);
    next();
  }
  function applyProjectState(saved: Project, keepSelection = false) {
    stateGenRef.current += 1;
    const nextKey = `${saved.id}:${saved.revision}`;
    setP(saved);
    setTrackedRevKey(nextKey);
    setHistory(false);
    setEditing(false);
    setCreating(false);
    setSample(0);
    setResult(undefined);
    setReview(false);
    setReviewer("");
    draft.startNew(saved.spec.questions, nextKey);
    const validIds = [...saved.spec.questions.map((q) => q.id), "prior", ""];
    if (!keepSelection || !validIds.includes(selected)) {
      setSelected(saved.spec.questions[0]?.id ?? "");
      setDestination("");
    } else if (destination && !saved.fields.some((f) => f.id === destination)) {
      setDestination("");
    }
  }
  async function test(current = p) {
    const gen = stateGenRef.current;
    await api<Report>(url + "/tests", { revision: current.revision });
    const latest = await api<Project>(url);
    if (gen !== stateGenRef.current || latest.revision !== current.revision)
      return;
    setP(latest);
    setSample(0);
    changePage(current.florida ? 4 : 1);
  }
  function save(next: Spec, action = "save") {
    run(
      action === "fault" || p.report
        ? "Saving and running scenarios"
        : "Saving revision",
      async () => {
        const saved = await api<Project>(url + "/" + action, {
          revision: p.revision,
          spec: next,
        });
        applyProjectState(saved, true);
        if (p.report || action === "fault") await test(saved);
      },
    );
  }
  function restore(entry: HistoryEntry) {
    if (entry.status === "copy-only") {
      openRestoreCopyDialog(entry);
      return;
    }
    if (entry.status === "unavailable" || entry.rev === p.revision) return;
    run("Restoring revision", async () => {
      const saved = await restoreProjectRevision(
        p.id,
        p.revision,
        entry.rev,
        {
          isWord: p.word,
          sourceChanged: Boolean(entry.sourceChanged),
          mode: "restore",
        },
      );
      applyProjectState(saved, false);
    });
  }
  function openRestoreCopyDialog(entry: HistoryEntry) {
    const stem = p.documentName.replace(/\.docx$/i, "").trim() || "Document";
    setHistory(false);
    setRestoreCopy({
      entry,
      name: `${stem} (r${entry.rev})`,
      error: "",
    });
  }
  function submitRestoreCopy(entry: HistoryEntry, copyName: string) {
    run("Creating copy from r" + entry.rev, async () => {
      const copied = await restoreProjectRevision(
        p.id,
        p.revision,
        entry.rev,
        {
          isWord: p.word,
          sourceChanged: true,
          mode: "copy",
          name: copyName,
        },
      );
      setRestoreCopy(null);
      open(copied);
    });
  }
  const prevHistory = p.history.find((h) => h.rev < p.revision);
  const prevStatus =
    prevHistory?.status ??
    (prevHistory ? "restorable" : "unavailable");
  const canUndoRevision = Boolean(prevHistory && prevStatus === "restorable");
  const undoTitle = !prevHistory
    ? "No earlier revision to undo"
    : prevStatus === "copy-only"
      ? `${prevHistory.reason || "Cannot restore over this revision."} Open Revision history to restore r${prevHistory.rev} as a copy.`
      : prevStatus === "unavailable"
        ? prevHistory.reason || `Previous revision r${prevHistory.rev} is unavailable.`
        : `Undo to r${prevHistory.rev}`;
  const switchTo = (i: number) => {
    const emptyAnswers = !Object.values(answers).some(Boolean);
    if (editingDoc) {
      leaveDocEdit(() => {
        if (i === 1 && !result && emptyAnswers) changePage(p.fields[0].page);
        setTab(i);
        setHistory(false);
        setPreview(false);
        setEditing(false);
        setCreating(false);
      });
      return;
    }
    if (i === tab) return;
    if (i === 1 && !result && emptyAnswers) changePage(p.fields[0].page);
    setTab(i);
    setHistory(false);
    setPreview(false);
    setEditing(false);
    setCreating(false);
  };
  const questionsById = new Map(spec.questions.map((q) => [q.id, q]));
  const active = draft.state.visible
    .map((id) => questionsById.get(id)!)
    .filter(Boolean);
  const missing = draft.state.missing.length > 0;
  function startNewMatter() {
    draft.startNew(spec.questions);
    setResult(undefined);
    setReview(false);
    changePage(p.fields[0].page);
  }
  function startSample(a: Answers) {
    draft.loadSnapshot(a, spec.questions);
    setResult(undefined);
    setReview(false);
    changePage(p.fields[0].page);
  }
  const sampleButtons = p.report && (
    <div className="row wrap">
      {p.report.cases.map((r, i) => (
        <button
          className={sample === i ? "tinted" : ""}
          key={i}
          onClick={() => {
            setSample(i);
            changePage(p.florida ? 4 : 1);
          }}
        >
          {r.name}
        </button>
      ))}
    </div>
  );
  const hasFault = Object.values(spec.bindings).some(
    (b) => b.question === "prior",
  );
  function editPlacements() {
    if (!p.flatSource) return;
    run("Opening field placements", async () => {
      const original = await api<Project>("projects/" + p.flatSource);
      const layout = p.fields.map((f): Placement => {
        const question = spec.questions.find(
          (q) => q.id === spec.bindings[f.id].question,
        );
        return {
          page: f.page,
          origin: f.id,
          label: f.label,
          type:
            f.type === "check"
              ? "check"
              : f.rows
                ? "text"
                : (question?.format ?? "text"),
          box: f.rows?.[0] ?? f.box,
          lines: f.rows?.slice(1),
        };
      });
      const target =
        p.fields.find(
          (f) =>
            f.id === destination && spec.bindings[f.id].question === selected,
        ) ??
        fields(selected)[0] ??
        p.fields.find((f) => f.page === page) ??
        p.fields[0];
      setPlacing({
        original: { ...original, layout },
        focus: p.fields.indexOf(target),
      });
      setHistory(false);
    });
  }
  if (placing)
    return (
      <FieldDesigner
        p={placing.original}
        {...{ brand, run, open, manage }}
        editing={{
          source: p,
          focus: placing.focus,
          cancel: () => setPlacing(undefined),
        }}
      />
    );
  return (
    <div className={"studio " + (preview ? "showpdf" : "")}>
      {pendingLeave && (
        <Modal
          title="Discard unsaved document edits?"
          close={() => setPendingLeave(null)}
        >
          <div className="ai-body">
            <p>
              You have unsaved changes to this Word document. Leaving now will
              discard your edits and keep the current saved copy unchanged.
            </p>
            <div className="row wrap">
              <div className="grow" />
              <button autoFocus onClick={() => setPendingLeave(null)}>
                Keep editing
              </button>
              <button
                className="destructive"
                onClick={() => {
                  const fn = pendingLeave;
                  setPendingLeave(null);
                  setEditingDoc(false);
                  setDocDirty(false);
                  fn();
                }}
              >
                Discard changes
              </button>
            </div>
          </div>
        </Modal>
      )}
      {restoreCopy && (
        <Modal
          title={`Restore r${restoreCopy.entry.rev} as copy`}
          close={() => setRestoreCopy(null)}
        >
          <form
            className="ai-body"
            onSubmit={(e) => {
              e.preventDefault();
              const clean = restoreCopy.name
                .trim()
                .replace(/\.docx$/i, "")
                .trim();
              if (!clean || clean.includes("/") || clean.includes("\\")) {
                setRestoreCopy({
                  ...restoreCopy,
                  error: "Enter a copy name (1–94 characters without slashes).",
                });
                return;
              }
              const target = restoreCopy.entry;
              setRestoreCopy(null);
              submitRestoreCopy(target, clean);
            }}
          >
            <p>
              {restoreCopy.entry.reason
                ? `${restoreCopy.entry.reason} `
                : ""}
              Create an independent draft copy from r{restoreCopy.entry.rev}
              {" "}with its exact Word document, mapping, and saved scenarios.
              The current interview remains on r{p.revision}.
            </p>
            <label>
              Copy name
              <input
                aria-label="Copy name"
                autoFocus
                maxLength={94}
                value={restoreCopy.name}
                onChange={(e) =>
                  setRestoreCopy({
                    ...restoreCopy,
                    name: e.target.value,
                    error: "",
                  })
                }
              />
            </label>
            {restoreCopy.error && (
              <div role="alert" className="ai-error">
                {restoreCopy.error}
              </div>
            )}
            <div className="row wrap">
              <div className="grow" />
              <button type="button" onClick={() => setRestoreCopy(null)}>
                Cancel
              </button>
              <button type="submit" className="primary">
                Restore as copy
              </button>
            </div>
          </form>
        </Modal>
      )}
      {sharing && <Share p={p} close={() => setSharing(false)} />}
      <header>
        <div className="bar">
          <div
            onClickCapture={(e) => {
              if (editingDoc && docDirty) {
                e.stopPropagation();
                e.preventDefault();
                setPendingLeave(() => () => {
                  (e.target as HTMLElement)?.closest("button")?.click();
                });
              }
            }}
          >
            {brand}
          </div>
          <ChevronRight className="crumb" />
          <button
            className="project-switch plain"
            aria-label="Project files"
            title="Manage documents and interviews"
            disabled={editing || creating || editingDoc}
            onClick={() => {
              setHistory(false);
              manage();
            }}
          >
            <FolderOpen />
            <span className="docname">
              {initial.name}
              <small>
                {initial.interviewName} · {initial.documentName}
              </small>
            </span>
            <ChevronDown />
          </button>
          <div className="active-interview">
            <b>{initial.interviewName}</b>
            <small>{initial.documentName}</small>
          </div>
          <button
            className="manage-files"
            disabled={editing || creating || editingDoc}
            onClick={() => {
              setHistory(false);
              manage();
            }}
          >
            {p.word ? "Files & interviews" : "PDFs & interviews"}
          </button>
          <div className="grow" />
          <button
            disabled={!canUndoRevision || editing || editingDoc}
            title={undoTitle}
            onClick={() => prevHistory && canUndoRevision && restore(prevHistory)}
          >
            <Undo2 />
            <span>Undo</span>
          </button>
          <button
            disabled={editing || editingDoc}
            onClick={() => setHistory(!history)}
          >
            <History /> r{p.revision}
          </button>
          <button
            className="primary"
            aria-label="Share"
            title="Share interview"
            disabled={editing || creating || editingDoc}
            onClick={() => {
              setHistory(false);
              setSharing(true);
            }}
          >
            <Share2 />
            <span>Share</span>
          </button>
          <SignOut />
          {history && (
            <div className="popover history">
              <b>Revision history</b>
              <p>Restoring creates a new draft.</p>
              {p.history.map((h) => {
                const st =
                  h.status ?? (h.rev === p.revision ? "current" : "restorable");
                return (
                  <div
                    key={h.rev}
                    className="history-entry"
                    data-rev={h.rev}
                    data-status={st}
                  >
                    <div className="history-meta">
                      <strong>r{h.rev}</strong>
                      <span>
                        {new Date(h.created + "Z").toLocaleString()}
                        {h.reviewer ? " · " + h.reviewer : ""}
                      </span>
                    </div>
                    <div className="history-actions">
                      {st === "current" ? (
                        <span className="history-tag">Current</span>
                      ) : st === "copy-only" ? (
                        <button
                          type="button"
                          aria-label={"Restore r" + h.rev + " as copy"}
                          onClick={() => openRestoreCopyDialog(h)}
                        >
                          Restore as copy…
                        </button>
                      ) : st === "unavailable" ? (
                        <span className="history-tag muted">Unavailable</span>
                      ) : (
                        <button
                          type="button"
                          aria-label={"Restore r" + h.rev}
                          onClick={() => restore(h)}
                        >
                          Restore
                        </button>
                      )}
                      {h.downloadable !== false && (
                        <a
                          className="button history-dl"
                          href={"/api/" + url + "/pdf/source?revision=" + h.rev}
                          aria-label={"Download r" + h.rev}
                          title={"Download r" + h.rev + " source"}
                        >
                          <FileDown />
                        </a>
                      )}
                    </div>
                    {h.reason && (
                      <small className="history-reason">{h.reason}</small>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </header>
      <div className="tabs">
        {p.word && (
          <button
            disabled={editing}
            className={editingDoc ? "active" : ""}
            onClick={() => {
              if (editingDoc) return;
              setEditingDoc(true);
              setHistory(false);
              setEditing(false);
              setCreating(false);
              setPreview(true);
            }}
          >
            <FileEdit />
            Edit document
          </button>
        )}
        {tabs.map(([label, Icon], i) => (
          <button
            key={i}
            disabled={(editing && i !== 0) || (!p.fields.length && i !== 0)}
            className={!editingDoc && tab === i ? "active" : ""}
            onClick={() => switchTo(i)}
          >
            <Icon />
            {label}
          </button>
        ))}
        <div className="grow" />
        <small>
          {p.reviewer ? "Approved by " + p.reviewer : "Draft"} · Saved locally
        </small>
        <button className="mobile" onClick={() => setPreview(!preview)}>
          {preview ? "Panel" : formatName}
        </button>
      </div>
      <div className="workspace">
        {editingDoc && p.word ? (
          docLoad.status === "ready" ? (
            <WordEditor
              mode="revise"
              editIntent={docLoad.intent}
              initialName={p.documentName}
              initialDoc={docLoad.doc}
              warnings={docLoad.warnings}
              existing={p}
              zoom={zoom}
              setZoom={setZoom}
              onDirtyChange={setDocDirty}
              onRevealDoc={() => setPreview(true)}
              saveReconciliation={saveReconciliation}
              onDismissReconciliation={() => setSaveReconciliation(null)}
              onCancel={() => {
                lostSaveRef.current = null;
                setSaveReconciliation(null);
                setEditingDoc(false);
                setDocDirty(false);
              }}
              onSave={async ({
                blob,
                bytes,
                meta,
                saveMode,
                copyName,
                editIntent,
                sourceHash,
                forceExplicitSave,
              }) => {
                const modeChoice: "replace" | "copy" =
                  saveMode === "replace" && editIntent === "original"
                    ? "replace"
                    : "copy";
                const cleanCopyName =
                  modeChoice === "copy" && copyName
                    ? copyName.replace(/\.docx$/i, "").trim()
                    : "";
                const canonicalJson = (val: unknown): string => {
                  if (val === null || typeof val !== "object") {
                    return JSON.stringify(val);
                  }
                  if (Array.isArray(val)) {
                    return "[" + val.map(canonicalJson).join(",") + "]";
                  }
                  const rec = val as Record<string, unknown>;
                  const keys = Object.keys(rec)
                    .filter((k) => rec[k] !== undefined)
                    .sort();
                  return (
                    "{" +
                    keys
                      .map((k) => JSON.stringify(k) + ":" + canonicalJson(rec[k]))
                      .join(",") +
                    "}"
                  );
                };
                const sha256Hex = async (data: Uint8Array): Promise<string> => {
                  if (!globalThis.crypto?.subtle) return "";
                  const buf = await globalThis.crypto.subtle.digest(
                    "SHA-256",
                    new Uint8Array(data),
                  );
                  return Array.from(new Uint8Array(buf))
                    .map((b) => b.toString(16).padStart(2, "0"))
                    .join("");
                };
                const nextHash = await sha256Hex(bytes);
                const payloadDesc = canonicalJson({
                  projectId: p.id,
                  document: p.document,
                  baseRevision: p.revision,
                  sourceHash: sourceHash ?? p.hash,
                  mode: modeChoice,
                  intent: editIntent,
                  copyName: cleanCopyName,
                  fileHash: nextHash,
                  meta,
                });
                const fingerprint =
                  (await sha256Hex(new TextEncoder().encode(payloadDesc))) ||
                  payloadDesc;
                const newOperationId = () => {
                  if (globalThis.crypto?.randomUUID) {
                    return globalThis.crypto.randomUUID();
                  }
                  return (
                    "op_" +
                    Date.now().toString(36) +
                    "_" +
                    Math.random().toString(36).slice(2, 12)
                  );
                };

                const prevReconcile = saveReconciliation;
                setSaveReconciliation(null);

                let operationId = newOperationId();
                let effectiveRevision = p.revision;
                let effectiveSourceHash = sourceHash ?? p.hash;

                if (forceExplicitSave) {
                  lostSaveRef.current = null;
                  if (
                    modeChoice === "replace" &&
                    prevReconcile?.savedMode === "replace" &&
                    prevReconcile.savedRevision
                  ) {
                    const latest = await api<Project>(url);
                    if (
                      latest.revision === prevReconcile.savedRevision &&
                      latest.canSaveInPlace
                    ) {
                      effectiveRevision = latest.revision;
                      effectiveSourceHash = latest.hash;
                    } else {
                      setSaveReconciliation({
                        message:
                          "The document changed on the server and cannot be replaced in place from this draft. Check the saved revision or save your updated draft as a copy.",
                        savedProjectId: p.id,
                        savedRevision: latest.revision,
                        savedMode: "replace",
                        pendingMode: "copy",
                        checkLabel: "Check saved revision",
                        saveLabel: "Save as copy…",
                      });
                      return false;
                    }
                  }
                } else if (lostSaveRef.current) {
                  const priorLost = lostSaveRef.current;
                  const opStatus = await checkWordReviseOperation(
                    p.id,
                    priorLost.operationId,
                  );
                  const sameAttempt = fingerprint === priorLost.fingerprint;
                  const certainNotFound =
                    opStatus.status === "not_found" &&
                    opStatus.certain &&
                    (!priorLost.bootId ||
                      !opStatus.bootId ||
                      opStatus.bootId === priorLost.bootId);
                  if (sameAttempt) {
                    if (
                      opStatus.status === "committed" &&
                      opStatus.projectId
                    ) {
                      const existingResult = await api<Project>(
                        "projects/" + opStatus.projectId,
                      );
                      lostSaveRef.current = null;
                      setEditingDoc(false);
                      setDocDirty(false);
                      if (existingResult.id === p.id) {
                        applyProjectState(existingResult, true);
                      } else {
                        open(existingResult);
                      }
                      return true;
                    }
                    if (certainNotFound) {
                      operationId = priorLost.operationId;
                    } else {
                      setSaveReconciliation({
                        message:
                          "Could not confirm whether your earlier save completed. Check the project before saving again.",
                        savedProjectId: p.id,
                        pendingMode: modeChoice,
                        pendingCopyName: copyName,
                        checkLabel: "Check project",
                        saveLabel: "Save again anyway",
                      });
                      return false;
                    }
                  } else if (opStatus.status === "committed") {
                    const savedDesc =
                      opStatus.mode === "copy"
                        ? `created “${opStatus.name || priorLost.copyName || "a copy"}”`
                        : `created revision r${opStatus.revision ?? p.revision + 1}`;
                    setSaveReconciliation({
                      message: `Your earlier save already ${savedDesc} without your latest changes. Check that saved result or save your updated draft explicitly.`,
                      savedProjectId: opStatus.projectId ?? p.id,
                      savedRevision: opStatus.revision,
                      savedName: opStatus.name,
                      savedMode: opStatus.mode ?? priorLost.mode,
                      pendingMode: modeChoice,
                      pendingCopyName: copyName,
                      checkLabel:
                        opStatus.mode === "copy"
                          ? "Check saved copy"
                          : "Check saved revision",
                      saveLabel: "Save updated draft",
                    });
                    return false;
                  } else if (certainNotFound) {
                    lostSaveRef.current = null;
                    operationId = newOperationId();
                  } else {
                    setSaveReconciliation({
                      message:
                        "Could not confirm whether your earlier save completed before your latest edits. Check the project before saving your updated draft explicitly.",
                      savedProjectId: p.id,
                      pendingMode: modeChoice,
                      pendingCopyName: copyName,
                      checkLabel: "Check project",
                      saveLabel: "Save updated draft",
                    });
                    return false;
                  }
                }

                const file = new File([blob], p.documentName, {
                  type: blob.type,
                });
                let capturedBootId: string | undefined;
                let requestSent = false;
                let updated: Project;
                try {
                  updated = await reviseWordProject(
                    p.id,
                    effectiveRevision,
                    p.workspace,
                    file,
                    meta,
                    {
                      mode: modeChoice,
                      name: copyName,
                      intent: editIntent,
                      sourceHash: effectiveSourceHash,
                      document: p.document,
                      operationId,
                      onBootId: (id) => {
                        capturedBootId = id;
                      },
                      onRequestSent: () => {
                        requestSent = true;
                      },
                    },
                  );
                } catch (e) {
                  const isDefinitiveClientRejection =
                    e instanceof ApiError &&
                    e.status >= 400 &&
                    e.status < 500 &&
                    e.status !== 408;
                  if (isDefinitiveClientRejection) {
                    lostSaveRef.current = null;
                    throw e;
                  }
                  if (
                    !requestSent ||
                    (e instanceof Error && e.message.includes("restart Docky"))
                  ) {
                    lostSaveRef.current = null;
                    throw e;
                  }
                  lostSaveRef.current = {
                    operationId,
                    fingerprint,
                    bootId: capturedBootId,
                    mode: modeChoice,
                    copyName: cleanCopyName,
                    baseRevision: effectiveRevision,
                    intent: editIntent,
                  };
                  if (
                    e instanceof ApiError &&
                    (e.status === 408 || e.status >= 500) &&
                    e.message ===
                      "Could not complete that action. Check your entries and try again."
                  ) {
                    throw new Error(
                      `The server did not confirm whether your save completed (HTTP ${e.status}). Try saving again to check the result before creating a duplicate.`,
                    );
                  }
                  throw e;
                }
                lostSaveRef.current = null;
                setSaveReconciliation(null);
                setEditingDoc(false);
                setDocDirty(false);
                if (updated.id === p.id) {
                  applyProjectState(updated, true);
                } else {
                  open(updated);
                }
                return true;
              }}
            />
          ) : (
            <>
              <section className="viewer">
                <div className="toolbar">
                  <strong>Word · Edit document</strong>
                </div>
                <div className="canvas">
                  <div className="paper word-status-card">
                    {docLoad.status === "loading" ||
                    docLoad.status === "idle" ? (
                      <div className="row">
                        <LoaderCircle className="spin" />
                        <span>Loading Word document…</span>
                      </div>
                    ) : docLoad.status === "error" ? (
                      <div className="word-unsupported-box">
                        <div role="alert" className="ai-error">
                          {docLoad.message}
                        </div>
                        <div className="row wrap">
                          <button
                            onClick={() => setDocReload((n) => n + 1)}
                          >
                            Retry
                          </button>
                          <button onClick={() => setEditingDoc(false)}>
                            Back to Map fields
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="word-unsupported-box">
                        <h2>Cannot edit this DOCX faithfully</h2>
                        <p>
                          This Word document uses layout features that Docky’s
                          lightweight editor cannot edit without changing the
                          original layout:
                        </p>
                        <ul>
                          {docLoad.reasons.map((r) => (
                            <li key={r}>{r}</li>
                          ))}
                        </ul>
                        <p>
                          Your original file is untouched. Map fields,
                          Interview, Tests, Share and Export remain available
                          with full original formatting.
                        </p>
                        <div className="row wrap">
                          <button
                            className="primary"
                            onClick={() => setEditingDoc(false)}
                          >
                            Back to Map fields
                          </button>
                          <button
                            onClick={() => {
                              setDocLoad({
                                status: "ready",
                                doc: docLoad.simplified,
                                warnings: [
                                  "Simplified editable copy — saving creates a new named copy and keeps the original untouched.",
                                ],
                                intent: "simplified-copy",
                              });
                              setDocDirty(true);
                            }}
                          >
                            Create simplified editable copy
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              </section>
              <section className="panel">
                <h2>Edit document</h2>
                <p>
                  {docLoad.status === "unsupported"
                    ? "The original document stays intact for mapping, filling, sharing and download."
                    : "Preparing the document editor…"}
                </p>
              </section>
            </>
          )
        ) : (
          <>
            <section className="viewer">
          <div className="toolbar">
            {p.word ? (
              <strong>Word · Text preview</strong>
            ) : (
              <>
                <button
                  className="plain"
                  aria-label="Previous page"
                  disabled={page === 1}
                  onClick={() => changePage(page - 1)}
                >
                  <ChevronLeft />
                </button>
                <select
                  aria-label="Page"
                  value={page}
                  onChange={(e) => changePage(+e.target.value)}
                >
                  {p.pages.map((n, i) => (
                    <option key={i} value={i + 1}>
                      Page {i + 1} of {p.pages.length} · {n} locations
                    </option>
                  ))}
                </select>
                <button
                  className="plain"
                  aria-label="Next page"
                  disabled={page === p.pages.length}
                  onClick={() => changePage(page + 1)}
                >
                  <ChevronRight />
                </button>
              </>
            )}
            <div className="grow" />
            <button
              className="plain"
              aria-label="Zoom out"
              disabled={zoom <= 60}
              onClick={() => setZoom(zoom - 20)}
            >
              <Minus />
            </button>
            {zoom}%
            <button
              className="plain"
              aria-label="Zoom in"
              disabled={zoom >= 200}
              onClick={() => setZoom(zoom + 20)}
            >
              <Plus />
            </button>
            <button
              className="plain"
              title="Fit page width"
              onClick={() => setZoom(100)}
            >
              <Scan />
            </button>
          </div>
          <div className="canvas">
            <div
              className="paper"
              style={{ width: zoom + "%", maxWidth: zoom * 8 }}
            >
              {p.word ? (
                <WordPreview
                  project={p}
                  selected={selected}
                  mapping={tab === 0}
                  editing={editing}
                  select={select}
                  zoom={zoom}
                  text={draft.text}
                  values={draft.values}
                  output={output}
                />
              ) : (
                <>
                  <img
                    key={page + (output?.pdf ?? "")}
                    alt={"Document page " + page}
                    src={
                      draft.image ??
                      (output?.pdf ?? "/api/" + url + "/pdf/source") +
                        "?page=" +
                        page
                    }
                    onLoad={live ? draft.reveal : undefined}
                  />
                  {draft.highlights.map((f) => {
                    const [x, y, w, h] = f.box;
                    return (
                      <span
                        aria-hidden="true"
                        key={f.locationId}
                        className="answer-location"
                        style={{
                          left: x * 100 + "%",
                          top: y * 100 + "%",
                          width: w * 100 + "%",
                          height: h * 100 + "%",
                        }}
                      />
                    );
                  })}
                  {tab === 0 &&
                    p.fields
                      .flatMap(locations)
                      .filter((f) => f.page === page)
                      .map((f) => {
                        const q = spec.bindings[f.id].question;
                        const [x, y, w, h] = f.box;
                        return (
                          <button
                            key={f.locationId}
                            id={f.locationId}
                            disabled={editing}
                            title={f.name + (f.option ? " · " + f.option : "")}
                            aria-label={
                              "Field " +
                              f.name +
                              (f.option ? " · " + f.option : "")
                            }
                            onClick={() => select(q, f)}
                            className={
                              "overlay " +
                              (!q || q === "prior"
                                ? "blank"
                                : selected === q
                                  ? "chosen"
                                  : "")
                            }
                            style={{
                              left: x * 100 + "%",
                              top: y * 100 + "%",
                              width: w * 100 + "%",
                              height: h * 100 + "%",
                            }}
                          />
                        );
                      })}
                </>
              )}
            </div>
          </div>
          <div className="legend">
            {tab === 0 ? (
              <>
                <i />
                Linked
                <i />
                Selected
                <i />
                Blank or unassigned
              </>
            ) : output ? (
              p.word ? (
                "Generated DOCX · Check layout in Word"
              ) : (
                "Generated PDF · Check every page"
              )
            ) : live ? (
              <div
                className="live-status"
                role="status"
                aria-busy={draft.loading}
              >
                {draft.error ? (
                  <>
                    <span title={draft.error}>Preview unavailable</span>
                    <button className="plain" onClick={draft.retry}>
                      Retry
                    </button>
                  </>
                ) : draft.loading ? (
                  "Updating preview…"
                ) : draft.overflow?.length ? (
                  <span title={draft.overflow.join(", ")}>
                    <AlertTriangle /> Check length · {draft.overflow[0]}
                  </span>
                ) : (
                  <>
                    <span className="live-dot" />
                    Live preview
                  </>
                )}
              </div>
            ) : (
              "Blank template"
            )}
            <div className="grow" />
            <a href={output?.pdf ?? "/api/" + url + "/pdf/source"}>
              <FileDown /> {output ? "Output" : "Original"}
            </a>
          </div>
        </section>
        <section className="panel" key={tab}>
          {tab === 0 && (
            <Mapper
              {...{
                p,
                selected,
                select,
                fields,
                save,
                editing,
                setEditing,
                editPlacements,
              }}
            />
          )}
          {tab === 1 && (
            <>
              <div className="row">
                <h2>{review ? "Review answers" : "Interview"}</h2>
                <div className="grow" />
                <button onClick={startNewMatter}>
                  <RotateCcw /> New matter
                </button>
              </div>
              <p>
                Use fictional answers only.{" "}
                {review
                  ? p.word
                    ? "Check your answers before generating the Word file."
                    : "Check each page before generating the PDF."
                  : "The preview follows your answers as you go."}
              </p>
              {p.blockers.length > 0 ? (
                <div className="notice">
                  {p.blockers.join(" ")}{" "}
                  <button onClick={() => switchTo(0)}>Review fields</button>
                </div>
              ) : (
                <>
                  {!review && p.scenarios.length > 0 && (
                    <div className="row wrap">
                      <small>Try a sample</small>
                      {p.scenarios.map((s) => (
                        <button
                          key={s.name}
                          onClick={() => startSample(s.answers)}
                        >
                          {s.name}
                        </button>
                      ))}
                    </div>
                  )}
                  {word && (
                    <WordTemplate
                      close={() => setWord(false)}
                      questions={active}
                      answers={draft.state.review}
                    />
                  )}
                  {review && !p.word && (
                    <button onClick={() => setWord(true)}>
                      Use answers in a Word template
                    </button>
                  )}
                  {result && (
                    <div className="card">
                      <b>
                        {result.issues.length
                          ? "Check the layout"
                          : "Document generated"}
                      </b>
                      <Issues p={p} output={result} />
                      <a className="button primary" href={result.pdf}>
                        <FileDown />{" "}
                        {p.word ? "Download Word document" : "Download sample"}
                      </a>
                      {p.parts?.map((part, i) => (
                        <a
                          className="button"
                          key={i}
                          href={result.pdf + "?part=" + (i + 1)}
                        >
                          <FileDown />
                          {part.name}
                        </a>
                      ))}
                      <button
                        className="mobile"
                        onClick={() => setPreview(true)}
                      >
                        View {formatName}
                      </button>
                    </div>
                  )}
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (missing) return;
                      if (!review) {
                        draft.complete();
                        setReview(true);
                        document.querySelector(".panel")?.scrollTo(0, 0);
                        return;
                      }
                      run("Assembling " + formatName, async () => {
                        const o = await api<Output>(url + "/render", {
                          revision: p.revision,
                          answers,
                        });
                        setResult(o);
                        changePage(o.issues[0]?.page ?? p.fields[0].page);
                        document.querySelector(".panel")?.scrollTo(0, 0);
                      });
                    }}
                  >
                    {active.map((q, i) => (
                      <div key={q.id}>
                        {q.group !== active[i - 1]?.group && <h4>{q.group}</h4>}
                        {review ? (
                          <div className="summary">
                            <span>{q.prompt}</span>
                            <b>
                              {show(
                                draft.state.review[q.id] ??
                                  (q.type === "check" ? false : ""),
                              )}
                            </b>
                          </div>
                        ) : (
                          <label className={q.type}>
                            {q.prompt}
                            {q.required ? " *" : ""}
                            {q.type === "choice" || optionsFor(q).length > 0 ? (
                              <Choice
                                required={q.required}
                                options={optionsFor(q)}
                                value={answers[q.id]}
                                change={(v) => draft.edit(q.id, v)}
                              />
                            ) : q.type === "check" ? (
                              <input
                                type="checkbox"
                                required={q.required}
                                checked={answers[q.id] === true}
                                onChange={(e) =>
                                  draft.edit(q.id, e.target.checked)
                                }
                              />
                            ) : q.format === "text" &&
                              fields(q.id).every((f) => f.rows?.length) ? (
                              <textarea
                                rows={5}
                                required={q.required}
                                maxLength={1500}
                                value={String(answers[q.id] ?? "")}
                                onBlur={draft.complete}
                                onChange={(e) =>
                                  draft.edit(q.id, e.target.value, true)
                                }
                              />
                            ) : (
                              <input
                                type={
                                  q.format === "phone"
                                    ? "tel"
                                    : q.format === "date" ||
                                        q.format === "email"
                                      ? q.format
                                      : "text"
                                }
                                inputMode={
                                  q.format === "currency" ||
                                  q.format === "number"
                                    ? "decimal"
                                    : undefined
                                }
                                placeholder={
                                  q.format === "currency"
                                    ? "0.00"
                                    : q.format === "number"
                                      ? "Enter a number"
                                      : undefined
                                }
                                pattern={
                                  q.format === "number"
                                    ? String.raw`[+\-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)`
                                    : q.format === "currency"
                                      ? String.raw`-?\$?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?`
                                      : undefined
                                }
                                required={q.required}
                                maxLength={1500}
                                value={String(answers[q.id] ?? "")}
                                onBlur={draft.complete}
                                onChange={(e) =>
                                  draft.edit(q.id, e.target.value, true)
                                }
                              />
                            )}
                          </label>
                        )}
                      </div>
                    ))}
                    <div className="actions">
                      {review && (
                        <button
                          type="button"
                          onClick={() => {
                            setReview(false);
                            setResult(undefined);
                            document.querySelector(".panel")?.scrollTo(0, 0);
                          }}
                        >
                          <ArrowLeft /> Edit answers
                        </button>
                      )}
                      <button
                        type="submit"
                        className="primary"
                        disabled={!!missing}
                      >
                        {review ? "Generate " + formatName : "Review answers"}
                        <ArrowRight />
                      </button>
                    </div>
                  </form>
                </>
              )}
            </>
          )}
          {tab === 2 && (
            <>
              <h2>Scenario tests</h2>
              <p>
                Check the generated files against saved expectations for this
                exact source document.
              </p>
              {p.custom && !creating && (
                <button onClick={() => setCreating(true)}>
                  {p.scenarios.length ? "Edit scenarios" : "Add two scenarios"}
                </button>
              )}
              {creating ? (
                <ScenarioEditor
                  p={p}
                  cancel={() => setCreating(false)}
                  onSave={(examples) =>
                    run("Saving and running checks", async () => {
                      const updated = await api<Project>(url + "/examples", {
                        revision: p.revision,
                        examples,
                      });
                      setP(updated);
                      setTrackedRevKey(`${updated.id}:${updated.revision}`);
                      setCreating(false);
                      setSample(0);
                      setReview(false);
                      draft.startNew(
                        updated.spec.questions,
                        `${updated.id}:${updated.revision}`,
                      );
                      setResult(undefined);
                      await test(updated);
                    })
                  }
                />
              ) : !p.scenarios.length ? (
                <div className="notice">
                  Add two fictional scenarios with independently reviewed
                  expectations before release.
                </div>
              ) : (
                <>
                  <div className="row wrap downloads">
                    <button
                      className="primary"
                      onClick={() =>
                        run("Running both scenarios", () => test())
                      }
                    >
                      <Play /> Run both tests
                    </button>
                    {p.florida &&
                      !hasFault &&
                      spec.bindings.f28.question === "q4" && (
                        <button onClick={() => save(spec, "fault")}>
                          <FlaskConical /> Simulate stale name
                        </button>
                      )}
                  </div>
                  {p.florida && !hasFault && (
                    <p>
                      Simulating a stale name saves a test-only revision with
                      the printed name linked to a prior answer. It clears
                      approval.
                    </p>
                  )}
                  {p.report && (
                    <>
                      <div
                        className={
                          "notice " + (p.report.passed ? "success" : "")
                        }
                      >
                        <b>
                          {p.report.passed ? (
                            <CircleCheck />
                          ) : (
                            <AlertTriangle />
                          )}
                          {
                            p.report.cases.filter((c) => !c.issues.length)
                              .length
                          }{" "}
                          of 2 passed · Revision {p.revision}
                        </b>
                        <div>
                          Each scenario starts with the original blank form.
                          Check the rendered pages for clipping.
                        </div>
                      </div>
                      {sampleButtons}
                      <Issues
                        p={p}
                        output={p.report.cases[sample]}
                        fix={(id) => {
                          const updated = structuredClone(spec);
                          updated.bindings[id] = { question: "q4" };
                          save(updated);
                        }}
                      />
                      <a className="button" href={output?.pdf}>
                        <FileDown /> Download sample {formatName}
                      </a>
                    </>
                  )}
                </>
              )}
            </>
          )}
          {tab === 3 && (
            <>
              <h2>Review &amp; export</h2>
              <p>Revision {p.revision} · Docky automation</p>
              <div className="card">
                <b>Release checks</b>
                {[
                  ...p.blockers,
                  ...(!p.report?.passed ? ["Pass both scenario tests."] : []),
                ].map((t) => (
                  <p key={t}>
                    <AlertTriangle /> {t}
                  </p>
                ))}
                {p.blockers.length === 0 && p.report?.passed && (
                  <p>
                    <Check /> Local checks passed
                  </p>
                )}
                <small>Source SHA-256</small>
                <code>{p.hash}</code>
              </div>
              {p.report && (
                <>
                  {sampleButtons}
                  <div className="row wrap downloads">
                    <a
                      className="button"
                      download={"report-r" + p.revision + ".json"}
                      href={
                        "data:application/json;charset=utf-8," +
                        encodeURIComponent(
                          JSON.stringify(
                            {
                              ...p.report,
                              hash: p.hash,
                              reviewer: p.reviewer,
                              approved: p.approved,
                            },
                            null,
                            2,
                          ),
                        )
                      }
                    >
                      <FileDown /> Test report
                    </a>
                    <a className="button" href={output?.pdf}>
                      <FileDown /> Sample {formatName}
                    </a>
                  </div>
                </>
              )}
              {p.approved ? (
                <div className="notice success">
                  <b>
                    <CircleCheck /> Reviewed by {p.reviewer}
                  </b>
                  {p.approved} UTC
                </div>
              ) : (
                <>
                  <label>
                    Reviewer name
                    <input
                      value={reviewer}
                      onChange={(e) => setReviewer(e.target.value)}
                      placeholder="Name of reviewer"
                    />
                  </label>
                  <button
                    disabled={
                      !reviewer.trim() ||
                      !p.report?.passed ||
                      !!p.blockers.length
                    }
                    onClick={() =>
                      run("Recording review", async () =>
                        setP(
                          await api(url + "/approve", {
                            revision: p.revision,
                            reviewer,
                          }),
                        ),
                      )
                    }
                  >
                    Approve revision {p.revision}
                  </button>
                </>
              )}
              <p>
                Approval records a local template review. Each assembled
                document still needs attorney review.
              </p>
              {p.approved && (
                <>
                  <a
                    className="button primary"
                    href={"/api/" + url + "/export/" + p.revision}
                  >
                    <PackageOpen /> Export Docky ZIP
                  </a>
                  <p>
                    Contains the blank template and automation rules without any
                    encryption keys. Exported ZIPs and downloaded documents are
                    readable outside Docky. Answers, test outputs and approval
                    stay separate.
                  </p>
                  {!p.word &&
                    !p.fields.some((f) => f.type === "choice") &&
                    !p.spec.questions.some((q) => q.type === "choice") && (
                      <details>
                        <summary>Experimental docassemble export</summary>
                        <p>
                          For testing on a separate server only. The interview
                          YAML and Python package have not been run in
                          docassemble. Local approval covers the Docky version
                          only.
                        </p>
                        <a
                          className="button"
                          href={
                            "/api/" +
                            url +
                            "/export/" +
                            p.revision +
                            "?docassemble=true"
                          }
                        >
                          Download draft source ZIP
                        </a>
                      </details>
                    )}
                </>
              )}
            </>
          )}
        </section>
          </>
        )}
      </div>
    </div>
  );
}

function Issues({
  p,
  output,
  fix,
}: {
  p: Project;
  output: Output;
  fix?: (id: string) => void;
}) {
  return (
    <>
      {output.issues.map((v, i) => (
        <div key={i} className="notice">
          <b>
            {v.field} · Page {v.page}
          </b>
          <div>{v.reason}</div>
          <div>
            Question ·{" "}
            {p.spec.questions.find((q) => q.id === v.question)?.prompt ??
              (v.question === "prior" ? "Test-only prior name" : "Unassigned")}
          </div>
          <div className="summary">
            Expected <strong>{show(v.expected)}</strong>
          </div>
          <div className="summary">
            Actual <strong>{show(v.actual)}</strong>
          </div>
          {v.suggestion && fix && (
            <>
              <p>
                Reconnect “{v.field}” to “
                {p.spec.questions.find((q) => q.id === v.suggestion)?.prompt}”.
                This changes the mapping for future matters.
              </p>
              <button className="primary" onClick={() => fix(v.id)}>
                Apply repair &amp; rerun
              </button>
            </>
          )}
        </div>
      ))}
      <details>
        <summary>
          Stored {p.word ? "Word" : "PDF"} values · {p.fields.length} fields
        </summary>
        {p.fields.map((f) => (
          <div className="summary" key={f.id}>
            <span>
              p{f.page} · {f.name}
            </span>
            <b>{show(output.stored[f.id])}</b>
          </div>
        ))}
      </details>
    </>
  );
}

function ScenarioEditor({
  p,
  onSave,
  cancel,
}: {
  p: Project;
  onSave: (examples: Scenario[]) => void;
  cancel: () => void;
}) {
  const [examples, update] = useState<Scenario[]>(
    p.scenarios.length
      ? structuredClone(p.scenarios)
      : [1, 2].map((i) => ({
          name: "Scenario " + i,
          answers: {},
          expected: {},
        })),
  );
  const [index, setIndex] = useState(0);
  const presets = usePresets();
  const row = examples[index];
  const scenarioPlan = compile(p.spec.questions);
  const scenarioVisible = new Set(
    initialize(scenarioPlan, { mode: "snapshot", answers: row.answers }).visible,
  );
  const save = () => update(structuredClone(examples));
  function input(
    values: Answers,
    key: string,
    label: string,
    type: string,
    options?: Field["options"] | string[],
    multiline = false,
  ) {
    const list = Array.isArray(options) ? options : Object.keys(options ?? {});
    return (
      <label className={type} key={key}>
        {label}
        {type === "choice" || list.length > 0 ? (
          <Choice
            options={list}
            value={values[key]}
            change={(v) => {
              values[key] = v;
              save();
            }}
          />
        ) : type === "check" ? (
          <input
            type="checkbox"
            checked={!!values[key]}
            onChange={(e) => {
              values[key] = e.target.checked;
              save();
            }}
          />
        ) : multiline ? (
          <textarea
            rows={4}
            maxLength={1500}
            value={String(values[key] ?? "")}
            onChange={(e) => {
              values[key] = e.target.value;
              save();
            }}
          />
        ) : (
          <input
            value={String(values[key] ?? "")}
            maxLength={1500}
            onChange={(e) => {
              values[key] = e.target.value;
              save();
            }}
          />
        )}
      </label>
    );
  }
  return (
    <>
      <div className="row">
        {examples.map((_, i) => (
          <button
            className={i === index ? "tinted" : ""}
            key={i}
            onClick={() => setIndex(i)}
          >
            Scenario {i + 1}
          </button>
        ))}
      </div>
      <label>
        Scenario name
        <input
          value={row.name}
          maxLength={60}
          onChange={(e) => {
            row.name = e.target.value;
            save();
          }}
        />
      </label>
      <h4>Fictional interview answers</h4>
      {p.spec.questions
        .filter((q) => scenarioVisible.has(q.id))
        .map((q) =>
          input(
            row.answers,
            q.id,
            q.prompt,
            q.type,
            questionOptions(
              q,
              p.fields.filter((f) => p.spec.bindings[f.id].question === q.id),
              presets,
            ),
            q.format === "text" &&
              p.fields
                .filter((f) => p.spec.bindings[f.id].question === q.id)
                .every((f) => f.rows?.length),
          ),
        )}
      <h4>Expected {p.word ? "Word" : "PDF"} values</h4>
      <p>
        Enter what each field should contain. Blank and unchecked entries are
        tested too. Expected values stay separate from the mapping.
      </p>
      {p.fields
        .filter((f) => f.type !== "unsupported")
        .map((f) =>
          input(
            row.expected!,
            f.id,
            "p" + f.page + " · " + f.name,
            f.type,
            f.options,
            !!f.rows,
          ),
        )}
      <div className="actions">
        <button onClick={cancel}>Cancel</button>
        {index === 0 ? (
          <button
            className="primary"
            onClick={() => {
              setIndex(1);
              document.querySelector(".panel")?.scrollTo(0, 0);
            }}
          >
            Next scenario
          </button>
        ) : (
          <button className="primary" onClick={() => onSave(examples)}>
            Save &amp; run both
          </button>
        )}
      </div>
    </>
  );
}

function Choice({
  options,
  value,
  change,
  required,
}: {
  options?: Field["options"] | string[];
  value?: string | boolean;
  change: (val: string) => void;
  required?: boolean;
}) {
  const list = Array.isArray(options) ? options : Object.keys(options ?? {});
  return (
    <select
      required={required}
      value={String(value ?? "")}
      onChange={(e) => change(e.target.value)}
    >
      <option value="">Leave blank</option>
      {list.map((option) => (
        <option key={option} value={option}>
          {option}
        </option>
      ))}
    </select>
  );
}

function wrapMarks(content: ReactNode, run: WordPreviewRun, key: string) {
  let node = content;
  if (run.underline) node = <u key={key + "u"}>{node}</u>;
  if (run.italic) node = <em key={key + "i"} className="word-italic">{node}</em>;
  if (run.bold) node = <strong key={key + "b"}>{node}</strong>;
  const style: React.CSSProperties = {};
  if (run.font) {
    const family = cssFontFamily(run.font);
    if (family) style.fontFamily = family;
  }
  if (run.size) {
    style.fontSize = `${(run.size / DEFAULT_WORD_FONT_SIZE).toFixed(4)}em`;
  }
  return (
    <span key={key} style={Object.keys(style).length ? style : undefined}>
      {node}
    </span>
  );
}

function WordPreview({
  project,
  selected,
  mapping,
  editing,
  select,
  zoom,
  text,
  values,
  output,
}: {
  project: Project;
  selected: string;
  mapping: boolean;
  editing: boolean;
  select: (id: string, field: Field) => void;
  zoom: number;
  text?: string;
  values?: Record<string, string>;
  output?: Output;
}) {
  const counts = new Map<string, number>();
  const byName = new Map(project.fields.map((f) => [f.name, f]));

  const renderField = (part: string, key: string) => {
    const f = byName.get(part);
    if (!f) return part;
    const q = project.spec.bindings[f.id]?.question ?? "";
    if (output) return String(output.stored[f.id] ?? "");
    if (!mapping && values !== undefined) {
      const v = values[part];
      return v ? v : <mark key={key}>{part}</mark>;
    }
    if (!mapping) return <mark key={key}>{part}</mark>;
    const index = counts.get(f.id) ?? 0;
    counts.set(f.id, index + 1);
    const locationId = f.id + "-" + index;
    return (
      <button
        key={key}
        id={locationId}
        aria-label={"Field " + part + " · " + (index + 1)}
        disabled={editing}
        className={!q ? "blank" : q === selected ? "chosen" : ""}
        onClick={() => select(q, { ...f, locationId })}
      >
        {part}
      </button>
    );
  };

  if (project.wordBlocks?.length && (mapping || output || values !== undefined || text === undefined)) {
    const elements: ReactNode[] = [];
    const blocks = project.wordBlocks;
    const marginLeft = project.wordLayout?.left ?? 1;
    const marginRight = project.wordLayout?.right ?? 1;
    const printable = Math.max(1.5, 8.5 - marginLeft - marginRight);
    const defaultFamily =
      cssFontFamily(project.wordLayout?.font) ?? DEFAULT_WORD_FONT.cssFamily;
    let i = 0;

    const blockCss = (b: WordPreviewBlock): React.CSSProperties | undefined => {
      const s: React.CSSProperties = {};
      if (b.align && b.align !== "left") s.textAlign = b.align;
      if (b.indentLeft) s.paddingLeft = `${(b.indentLeft / printable) * 100}%`;
      if (b.indentRight) s.paddingRight = `${(b.indentRight / printable) * 100}%`;
      if (b.firstLineIndent)
        s.textIndent = `${(b.firstLineIndent / printable) * 100}%`;
      return Object.keys(s).length ? s : undefined;
    };

    const renderTextWithBreaks = (value: string, keyPrefix: string) => {
      if (!value.includes("\n")) return value;
      const lines = value.split("\n");
      return lines.map((part, idx) => (
        <span key={`${keyPrefix}-l${idx}`}>
          {part}
          {idx < lines.length - 1 && <br />}
        </span>
      ));
    };

    const renderBlockInner = (b: WordPreviewBlock, idx: number) =>
      b.runs.length
        ? b.runs.map((run, rIdx) => {
            const k = `${idx}-${rIdx}`;
            const inner =
              run.field !== undefined
                ? renderField(run.field, k)
                : renderTextWithBreaks(run.text ?? "", k);
            return wrapMarks(inner, run, k);
          })
        : "\u00A0";

    while (i < blocks.length) {
      const b = blocks[i];
      if (b.list) {
        const listKind = b.list;
        const items: ReactNode[] = [];
        const start = i;
        while (i < blocks.length && blocks[i].list === listKind) {
          const item = blocks[i];
          const style =
            item.align && item.align !== "left"
              ? { textAlign: item.align }
              : undefined;
          items.push(
            <li key={i} style={style}>
              {renderBlockInner(item, i)}
            </li>,
          );
          i++;
        }
        elements.push(
          listKind === "bullet" ? (
            <ul key={"ul-" + start}>{items}</ul>
          ) : (
            <ol key={"ol-" + start}>{items}</ol>
          ),
        );
        continue;
      }
      const style = blockCss(b);
      if (b.kind === "heading1") {
        elements.push(
          <h1 key={i} style={style}>
            {renderBlockInner(b, i)}
          </h1>,
        );
      } else if (b.kind === "heading2") {
        elements.push(
          <h2 key={i} style={style}>
            {renderBlockInner(b, i)}
          </h2>,
        );
      } else {
        elements.push(
          <p key={i} style={style}>
            {renderBlockInner(b, i)}
          </p>,
        );
      }
      i++;
    }
    return (
      <div
        className="word-sheet word-sheet-rich"
        style={{
          fontSize: zoom * 0.18,
          fontFamily: defaultFamily,
          paddingLeft: `${(marginLeft / 8.5) * 100}%`,
          paddingRight: `${(marginRight / 8.5) * 100}%`,
        }}
      >
        {elements}
      </div>
    );
  }

  const source = project.wordText ?? "";
  const parts = source.split(
    /\{\{[ \t]*([a-zA-Z][a-zA-Z_0-9]{0,79})[ \t]*\}\}/g,
  );
  return (
    <div className="word-sheet" style={{ fontSize: zoom * 0.18 }}>
      {!mapping && text !== undefined && !output
        ? text
        : parts.map((part, i) => {
            if (i % 2 === 0) return part;
            return renderField(part, String(i));
          })}
    </div>
  );
}
