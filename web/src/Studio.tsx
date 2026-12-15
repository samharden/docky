import { SignOut } from "./OwnerGate";
import { useEffect, useState, type ReactNode } from "react";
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
  AlertTriangle,
  ArrowRight,
  CircleCheck,
  RotateCcw,
  Play,
  FlaskConical,
} from "lucide-react";
import {
  api,
  locations,
  visibleIds,
  show,
  type InterviewSession,
  type Answers,
  type Scenario,
  type Field,
  type Output,
  type Project,
  type Placement,
  type Question,
  type Report,
  type Spec,
} from "./types";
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
  const [review, setReview] = useState(session?.review ?? false);
  const [sample, setSample] = useState(0);
  const [reviewer, setReviewer] = useState("");
  const [editing, setEditing] = useState(false);
  const [creating, setCreating] = useState(false);
  const [preview, setPreview] = useState(false);
  const url = "projects/" + p.id;
  const spec = p.spec;
  const output =
    tab === 1 ? result : tab >= 2 ? p.report?.cases[sample] : undefined;
  const live = tab === 1 && !result && !p.blockers.length;
  const draft = useLivePreview(p, live, page, setPage, session?.answers);
  const { answers, setAnswers } = draft;
  useEffect(() => {
    sessions.set(p.id, {
      revision: p.revision,
      answers,
      tab,
      page,
      review,
      result,
    });
  }, [sessions, p.id, p.revision, answers, tab, page, review, result]);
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
  async function test(current = p) {
    await api<Report>(url + "/tests", { revision: current.revision });
    setP(await api(url));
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
        setP(saved);
        setHistory(false);
        setEditing(false);
        setSample(0);
        setResult(undefined);
        setReview(false);
        setAnswers({});
        if (
          ![...saved.spec.questions.map((q) => q.id), "prior", ""].includes(
            selected,
          )
        )
          setSelected(saved.spec.questions[0]?.id ?? "");
        if (p.report || action === "fault") await test(saved);
      },
    );
  }
  function restore(rev: number) {
    run("Restoring revision", async () => {
      const saved = await api<Project>(url + "/restore", {
        revision: p.revision,
        restore: rev,
      });
      setP(saved);
      setHistory(false);
      setResult(undefined);
      setAnswers({});
      setReview(false);
      setCreating(false);
      setSample(0);
      setSelected(saved.spec.questions[0]?.id ?? "");
      if (saved.scenarios.length && p.report) await test(saved);
    });
  }
  const switchTo = (i: number) => {
    if (i === tab) return;
    if (i === 1 && !result && !Object.keys(answers).length)
      changePage(p.fields[0].page);
    setTab(i);
    setHistory(false);
    setPreview(false);
    setEditing(false);
    setCreating(false);
  };
  const visible = visibleIds(spec.questions, answers);
  const active = spec.questions.filter((q) => visible.has(q.id));
  const missing = active.find(
    (q) => q.required && !String(answers[q.id] || "").trim(),
  );
  function start(a: Answers) {
    setAnswers(a);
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
      {sharing && <Share p={p} close={() => setSharing(false)} />}
      <header>
        <div className="bar">
          {brand}
          <ChevronRight className="crumb" />
          <button
            className="project-switch plain"
            aria-label="Project files"
            title="Manage PDFs and interviews"
            disabled={editing || creating}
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
            disabled={editing || creating}
            onClick={() => {
              setHistory(false);
              manage();
            }}
          >
            PDFs &amp; interviews
          </button>
          <div className="grow" />
          <button
            disabled={p.revision === 1 || editing}
            title="Undo last revision"
            onClick={() => restore(p.revision - 1)}
          >
            <Undo2 />
            <span>Undo</span>
          </button>
          <button disabled={editing} onClick={() => setHistory(!history)}>
            <History /> r{p.revision}
          </button>
          <button
            className="primary"
            aria-label="Share"
            title="Share interview"
            disabled={editing || creating}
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
              {p.history.map((h) => (
                <button
                  key={h.rev}
                  disabled={h.rev === p.revision}
                  onClick={() => restore(h.rev)}
                >
                  r{h.rev} · {new Date(h.created + "Z").toLocaleString()}{" "}
                  {h.reviewer || ""}
                </button>
              ))}
            </div>
          )}
        </div>
      </header>
      <div className="tabs">
        {tabs.map(([label, Icon], i) => (
          <button
            key={i}
            disabled={(editing && i !== 0) || (!p.fields.length && i !== 0)}
            className={tab === i ? "active" : ""}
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
          {preview ? "Panel" : "PDF"}
        </button>
      </div>
      <div className="workspace">
        <section className="viewer">
          <div className="toolbar">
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
                          "Field " + f.name + (f.option ? " · " + f.option : "")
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
              "Generated PDF · Check every page"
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
                <button onClick={() => start({})}>
                  <RotateCcw /> New matter
                </button>
              </div>
              <p>
                Use fictional answers only.{" "}
                {review
                  ? "Check each page before generating the PDF."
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
                        <button key={s.name} onClick={() => start(s.answers)}>
                          {s.name}
                        </button>
                      ))}
                    </div>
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
                        <FileDown /> Download sample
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
                        View PDF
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
                      run("Assembling PDF", async () => {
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
                                answers[q.id] ??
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
                                change={(v) =>
                                  draft.edit(q.id, { ...answers, [q.id]: v })
                                }
                              />
                            ) : q.type === "check" ? (
                              <input
                                type="checkbox"
                                required={q.required}
                                checked={answers[q.id] === true}
                                onChange={(e) => {
                                  const a = {
                                    ...answers,
                                    [q.id]: e.target.checked,
                                  };
                                  draft.edit(q.id, a);
                                }}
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
                                  draft.edit(
                                    q.id,
                                    { ...answers, [q.id]: e.target.value },
                                    true,
                                  )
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
                                value={
                                  q.format === "date"
                                    ? String(answers[q.id] ?? "").replace(
                                        /^(\d{2})\/(\d{2})\/(\d{4})$/,
                                        "$3-$1-$2",
                                      )
                                    : String(answers[q.id] ?? "")
                                }
                                onBlur={draft.complete}
                                onChange={(e) =>
                                  draft.edit(
                                    q.id,
                                    {
                                      ...answers,
                                      [q.id]:
                                        q.format === "date"
                                          ? e.target.value.replace(
                                              /^(\d{4})-(\d{2})-(\d{2})$/,
                                              "$2/$3/$1",
                                            )
                                          : e.target.value,
                                    },
                                    true,
                                  )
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
                        {review ? "Generate PDF" : "Review answers"}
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
                exact source PDF.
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
                      setCreating(false);
                      setSample(0);
                      setReview(false);
                      setAnswers({});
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
                        <FileDown /> Download sample PDF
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
                      <FileDown /> Sample PDF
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
                    encryption keys. Exported ZIPs and downloaded PDFs are
                    readable outside Docky. Answers, test outputs and approval
                    stay separate.
                  </p>
                  {!p.fields.some((f) => f.type === "choice") && (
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
        <summary>Stored PDF values · {p.fields.length} fields</summary>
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
        .filter((q) => visibleIds(p.spec.questions, row.answers).has(q.id))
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
      <h4>Expected PDF values</h4>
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
