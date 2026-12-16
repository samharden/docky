import { WordTemplate, type WordDraft } from "./WordTemplate";
import { WordDraftStudio } from "./WordStudio";
import { SignOut, OwnerGate } from "./OwnerGate";
import { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity,
  Inbox,
  ScanLine,
  FileText,
  Settings2,
  ArrowRight,
  ChevronRight,
  Pencil,
  Trash2,
  Landmark,
  Apple,
  UploadCloud,
  X,
  FolderOpen,
  Monitor,
  LoaderCircle,
  AlertCircle,
} from "lucide-react";
import {
  api,
  type Project,
  type Summary,
  type Workspace,
  type InterviewSession,
} from "./types";
import { ProjectFiles, uploadFiles, type Manager } from "./ProjectFiles";
import { AISettings, Modal } from "./AISettings";
import { Submissions } from "./Submissions";
import { Studio } from "./Studio";
import "@fontsource-variable/inter/index.css";
import "@fontsource-variable/newsreader/index.css";
import "./style.css";

function App() {
  const [word, setWord] = useState<{ file?: File }>();
  const [wordDraft, setWordDraft] = useState<WordDraft>();
  const [submissions, setSubmissions] = useState(
    location.hash === "#submissions",
  );
  const [ai, setAI] = useState(location.hash === "#settings");
  const [deleting, setDeleting] = useState<Summary>();
  const [manager, setManager] = useState<Manager>();
  const sessions = useRef(new Map<string, InterviewSession>());
  const [list, setList] = useState<Summary[]>([]);
  const [project, setProject] = useState<Project>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [diag, setDiag] = useState<{
    python: string;
    version: string;
    dependencies: Record<string, string>;
    encryption?: {
      enabled: boolean;
      version: number;
      provider: string;
      keyId: string;
    };
  }>();
  const [hosted, setHosted] = useState(false);
  const [drag, setDrag] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  async function run(label: string, fn: () => Promise<void>) {
    setError("");
    setBusy(label);
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  function go(p?: Project, inbox = false) {
    setWordDraft(undefined);
    setSubmissions(inbox);
    if (!p || p.workspace !== project?.workspace) sessions.current.clear();
    setManager(undefined);
    setProject(p);
    setError("");
    setDiag(undefined);
    if (!p && !inbox)
      run("Loading library", async () => setList(await api("projects")));
    history.replaceState(
      null,
      "",
      p ? "#" + p.id : inbox ? "#submissions" : location.pathname,
    );
  }
  useEffect(() => {
    api<{ hosted?: boolean }>("health")
      .then((r) => setHosted(!!r.hosted))
      .catch(() => {});
    const id = location.hash.slice(1);
    if (/^[a-f0-9]{32}$/.test(id))
      run("Opening document", async () => go(await api("projects/" + id)));
    else go(undefined, id === "submissions");
    const openSettings = () => {
      if (location.hash === "#submissions") {
        go(undefined, true);
        return;
      }
      if (location.hash === "#settings") {
        setAI(true);
        history.replaceState(null, "", location.pathname);
      }
    };
    window.addEventListener("hashchange", openSettings);
    return () => window.removeEventListener("hashchange", openSettings);
  }, []);
  function manage(id: string, rename = false) {
    run("Opening project", async () =>
      setManager({ data: await api("workspaces/" + id), rename }),
    );
  }
  function refresh(w: Workspace) {
    setList((old) =>
      old.map((item) =>
        item.id === w.id
          ? {
              ...item,
              name: w.name,
              documents: w.documents.length,
              words: w.documents.filter((d) => d.word).length,
              interviews: w.documents.reduce(
                (n, d) => n + d.interviews.length,
                0,
              ),
            }
          : item,
      ),
    );
    if (project) {
      const doc = w.documents.find((d) => d.id === project.document)!;
      const interview = doc.interviews.find((i) => i.id === project.id)!;
      setProject({
        ...project,
        name: w.name,
        documentName: doc.name,
        interviewName: interview.name,
      });
    }
  }
  function upload(input: File[] | string) {
    if (Array.isArray(input) && input.some((f) => /\.docx$/i.test(f.name))) {
      if (input.length > 1)
        setError("Open one Word template at a time, separately from PDFs.");
      else {
        setError("");
        setWord({ file: input[0] });
      }
      return;
    }
    run("Reading document fields", async () => {
      const files =
        typeof input === "string"
          ? [
              new File(
                [await (await fetch("/api/fixtures/" + input)).blob()],
                input + ".pdf",
              ),
            ]
          : input;
      const { first, errors } = await uploadFiles(files, undefined, setBusy);
      go(first);
      if (files.length > 1)
        setManager({
          data: await api("workspaces/" + first.workspace),
          errors,
        });
    });
  }
  const brand = (
    <button
      className="brand plain"
      title="Back to library"
      onClick={() => go()}
    >
      <img width="34" height="34" src="/mark.svg" />
      Docky
    </button>
  );
  return (
    <>
      {word && (
        <WordTemplate
          initial={word.file}
          hosted={hosted}
          close={() => setWord(undefined)}
          openEditor={(draft) => {
            setWord(undefined);
            setWordDraft(draft);
          }}
          save={async (blank) => {
            const { first } = await uploadFiles([blank]);
            setWord(undefined);
            go(first);
          }}
        />
      )}
      {ai && <AISettings close={() => setAI(false)} />}
      {deleting && (
        <Modal title="Delete project?" close={() => setDeleting(undefined)}>
          <div className="ai-body">
            <p>
              Deleting <strong>{deleting.name}</strong> permanently removes{" "}
              {deleting.documents} {deleting.words ? "document" : "PDF"}
              {deleting.documents === 1 ? "" : "s"} and {deleting.interviews}{" "}
              interview
              {deleting.interviews === 1 ? "" : "s"} from Docky, including
              revisions, generated files and submitted forms.
            </p>
            <p>
              All magic links for this project will stop working. Files saved
              outside Docky will stay on disk. This cannot be undone.
            </p>
            <div className="row wrap">
              <button autoFocus onClick={() => setDeleting(undefined)}>
                Cancel
              </button>
              <button
                className="destructive"
                onClick={() => {
                  const { name, id, documents, interviews } = deleting;
                  setDeleting(undefined);
                  run("Deleting project", async () => {
                    await api("workspaces/" + id + "/delete", {
                      name,
                      documents,
                      interviews,
                      confirm: true,
                    });
                    setList((old) => old.filter((item) => item.id !== id));
                    setList(await api("projects"));
                  });
                }}
              >
                <Trash2 /> Delete project
              </button>
            </div>
          </div>
        </Modal>
      )}
      {manager && (
        <ProjectFiles
          initial={manager}
          active={project?.id}
          changed={refresh}
          open={go}
          close={() => setManager(undefined)}
        />
      )}
      {busy && (
        <div className="busy" role="status">
          <span>
            <LoaderCircle className="spin" />
            {busy}…
          </span>
        </div>
      )}
      {error && (
        <div className="toast" role="alert">
          <AlertCircle />
          {error}
          <button
            className="plain"
            aria-label="Dismiss error"
            onClick={() => setError("")}
          >
            <X />
          </button>
        </div>
      )}
      {wordDraft ? (
        <WordDraftStudio
          draft={wordDraft}
          brand={brand}
          onSaved={(saved) => {
            setWordDraft(undefined);
            go(saved);
          }}
          onCancel={() => {
            setWordDraft(undefined);
            go();
          }}
        />
      ) : project ? (
        <Studio
          key={project.id}
          initial={project}
          open={go}
          run={run}
          brand={brand}
          manage={() => manage(project.workspace)}
          sessions={sessions.current}
        />
      ) : (
        <>
          <header>
            <div className="shell bar library-bar">
              {brand}
              <span className="divider" />
              <nav aria-label="Library">
                <button
                  className="plain"
                  aria-current={!submissions ? "page" : undefined}
                  onClick={() => go()}
                >
                  <FolderOpen />
                  Projects
                </button>
                <button
                  className="plain"
                  aria-current={submissions ? "page" : undefined}
                  onClick={() => go(undefined, true)}
                >
                  <Inbox />
                  Submissions
                </button>
              </nav>
              <div className="grow" />
              <button
                className="plain"
                aria-label="AI settings"
                onClick={() => setAI(true)}
              >
                <Settings2 />
                <span>AI settings</span>
              </button>
              <button
                className="plain status"
                onClick={() =>
                  diag
                    ? setDiag(undefined)
                    : run("Checking system", async () =>
                        setDiag(await api("health")),
                      )
                }
              >
                <i /> {hosted ? "Hosted workspace" : "Local workspace"}{" "}
                <Activity />
              </button>
              <SignOut />
              {diag && (
                <div className="popover">
                  <b>
                    <Monitor /> {hosted ? "Hosted system" : "Local system"}
                  </b>
                  <p>
                    Docky {diag.version} · Python {diag.python}
                  </p>
                  {Object.entries(diag.dependencies).map(([key, value]) => (
                    <p key={key}>
                      {key} · {value}
                    </p>
                  ))}
                  <small>
                    {hosted ? "Postgres" : "SQLite"} connected
                    {diag.encryption?.enabled
                      ? ` · Encrypted (${diag.encryption.keyId})`
                      : ""}{" "}
                    · AI optional
                  </small>
                </div>
              )}
            </div>
          </header>
          {submissions ? (
            <Submissions />
          ) : (
            <main className="shell library">
              <h1>My projects</h1>
              <p>
                Turn PDFs, Word templates and scans into reusable interviews and
                test the documents they produce.
              </p>
              <input
                hidden
                ref={file}
                type="file"
                multiple
                accept=".pdf,.jpg,.jpeg,.png,.zip,.docx"
                onChange={(e) => {
                  if (e.target.files?.length)
                    upload(Array.from(e.target.files));
                  e.target.value = "";
                }}
              />
              <section
                className={"upload " + (drag ? "drag" : "")}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDrag(true);
                }}
                onDragLeave={() => setDrag(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDrag(false);
                  if (e.dataTransfer.files.length)
                    upload(Array.from(e.dataTransfer.files));
                }}
              >
                <div>
                  <h2>Start a new project</h2>
                  <p>
                    Drop a PDF, scan, Word template, Docky ZIP or docassemble
                    ZIP here.
                  </p>
                  <div className="row">
                    <button
                      className="primary"
                      onClick={() => file.current?.click()}
                    >
                      <UploadCloud /> Choose files
                    </button>
                    <button onClick={() => setWord({})}>
                      <FileText />
                      Word templates
                    </button>
                  </div>
                  <div>
                    <small>
                      Forms and ZIPs up to {hosted ? 4 : 12} MB · DOCX up to{" "}
                      {hosted ? 4 : 8}
                      MB
                    </small>
                  </div>
                </div>
                <img src="/illustration.svg" alt="" />
              </section>
              {list.length > 0 && (
                <>
                  <h3>
                    <FolderOpen /> Saved projects <em>{list.length}</em>
                  </h3>
                  <section className="projects">
                    {list.map((item) => (
                      <div className="library-item" key={item.id}>
                        <button
                          className="project-open"
                          onClick={() =>
                            item.interviews > 1
                              ? manage(item.id)
                              : run("Opening project", async () =>
                                  go(await api("projects/" + item.id)),
                                )
                          }
                        >
                          <FolderOpen />
                          <span className="grow">
                            {item.name}
                            <small>
                              {item.documents}{" "}
                              {item.words === item.documents
                                ? "Word template"
                                : item.words
                                  ? "document"
                                  : "PDF"}
                              {item.documents === 1 ? "" : "s"} ·{" "}
                              {item.interviews} interview
                              {item.interviews === 1 ? "" : "s"} ·{" "}
                              {new Date(item.created + "Z").toLocaleString()}
                            </small>
                          </span>
                          <em
                            className={
                              item.approved === item.interviews ? "ok" : ""
                            }
                          >
                            {item.approved === item.interviews
                              ? "Approved"
                              : item.approved
                                ? item.approved + " approved"
                                : "Draft"}
                          </em>
                          <ChevronRight />
                        </button>
                        <button
                          className="plain rename"
                          aria-label={"Rename project " + item.name}
                          title="Rename project"
                          onClick={() => manage(item.id, true)}
                        >
                          <Pencil />
                        </button>
                        <button
                          className="plain rename trash"
                          title="Delete project"
                          aria-label={"Delete project " + item.name}
                          onClick={() => setDeleting(item)}
                        >
                          <Trash2 />
                        </button>
                      </div>
                    ))}
                  </section>
                </>
              )}
              <h3>Start with a sample</h3>
              <section className="samples">
                <button onClick={() => upload("12.915")}>
                  <span className="tile">
                    <Landmark />
                  </span>
                  <span className="grow">
                    Florida Family Law Form 12.915
                    <small>43 fields · 4 pages · Mapping repair exercise</small>
                  </span>
                  <ArrowRight />
                </button>
                <button onClick={() => upload("fruits")}>
                  <span className="tile mint">
                    <Apple />
                  </span>
                  <span className="grow">
                    Favorite fruits
                    <small>4 fields · 1 page · Simple text interview</small>
                  </span>
                  <ArrowRight />
                </button>
                <button onClick={() => upload("visitor")}>
                  <span className="tile mint">
                    <FileText />
                  </span>
                  <span className="grow">
                    Flat visitor form
                    <small>1 page · Place text fields and a checkbox</small>
                  </span>
                  <ArrowRight />
                </button>
                <button onClick={() => upload("visitor-scan")}>
                  <span className="tile">
                    <ScanLine />
                  </span>
                  <span className="grow">
                    Scanned visitor form
                    <small>1 page · Try local text recognition</small>
                  </span>
                  <ArrowRight />
                </button>
              </section>
              <footer>
                Local pilot · Use public blank forms and fictional answers only.
                Jev and internet sharing are optional.
              </footer>
            </main>
          )}
        </>
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(
  <OwnerGate>
    <App />
  </OwnerGate>,
);
