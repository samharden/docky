import { PacketBuilder } from "./PacketBuilder";
import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  ChevronRight,
  FileText,
  FolderOpen,
  LoaderCircle,
  MessagesSquare,
  Pencil,
  Plus,
  UploadCloud,
  X,
} from "lucide-react";
import { api, type Project, type Workspace, type DocumentEntry } from "./types";

export async function uploadFiles(
  files: File[],
  workspace?: string,
  progress?: (message: string) => void,
) {
  let first: Project | undefined;
  const errors: string[] = [];
  for (const [index, file] of files.entries()) {
    progress?.("Reading file " + (index + 1) + " of " + files.length);
    const form = new FormData();
    form.append("file", file);
    try {
      const added = await api<Project>(
        "projects" + (workspace ? "?workspace=" + workspace : ""),
        form,
      );
      first ??= added;
      workspace = added.workspace;
    } catch (e) {
      errors.push(file.name + " — " + (e as Error).message);
    }
  }
  if (!first)
    throw Error(errors.join(" · ") || "Choose a PDF, scan or Docky package.");
  return { first, errors };
}

export type Manager = { data: Workspace; rename?: boolean; errors?: string[] };
type Edit = {
  kind: "project" | "PDF" | "interview" | "new";
  name: string;
  doc?: DocumentEntry;
  interview?: string;
};
type Props = {
  initial: Manager;
  active?: string;
  close: () => void;
  open: (p: Project) => void;
  changed: (w: Workspace) => void;
};

export function ProjectFiles({ initial, active, close, open, changed }: Props) {
  const [packet, build] = useState(false);
  const [w, setWorkspace] = useState(initial.data);
  const [edit, setEdit] = useState<Edit | undefined>(
    initial.rename ? { kind: "project", name: w.name } : undefined,
  );
  const [busy, setBusy] = useState("");
  const [messages, setMessages] = useState(initial.errors ?? []);
  const [added, setAdded] = useState("");
  const [drag, setDrag] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const base = "workspaces/" + w.id;
  const count = w.documents.reduce((n, d) => n + d.interviews.length, 0);
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    if (edit)
      dialog.current
        ?.querySelector<HTMLInputElement>("input[name=name]")
        ?.select();
  }, [edit]);
  function back() {
    if (packet) {
      build(false);
      return;
    }
    if (!edit || initial.rename) close();
    else {
      setMessages([]);
      setEdit(undefined);
    }
  }
  function begin(action: Edit) {
    setMessages([]);
    setEdit(action);
  }
  async function perform(label: string, work: () => Promise<void>) {
    if (busy) return;
    setBusy(label);
    setMessages([]);
    try {
      await work();
    } catch (e) {
      setMessages([(e as Error).message]);
    } finally {
      setBusy("");
    }
  }
  function refresh(next: Workspace) {
    setWorkspace(next);
    changed(next);
  }
  function add(files: File[]) {
    if (!files.length) return;
    perform("Reading files", async () => {
      const { first, errors } = await uploadFiles(files, w.id, setBusy);
      refresh(await api(base));
      setMessages(errors);
      setAdded(first.document);
      requestAnimationFrame(() =>
        document
          .getElementById("doc-" + first.document)
          ?.scrollIntoView({ block: "nearest" }),
      );
    });
  }
  function pencil(action: Edit) {
    const title = "Rename " + action.kind;
    return (
      <button
        className="plain icon-pencil"
        disabled={!!busy}
        title={title}
        aria-label={title + " " + action.name}
        onClick={() => begin(action)}
      >
        <Pencil />
      </button>
    );
  }
  return (
    <dialog
      ref={dialog}
      aria-label={
        edit
          ? edit.kind === "new"
            ? "New interview"
            : "Rename " + edit.kind
          : "Project files"
      }
      className={"project-dialog" + (edit ? " compact" : "")}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) back();
      }}
    >
      <div className="manager-head">
        <div className="row">
          <span className="manager-tag">
            <FolderOpen /> {edit ? w.name : "Project files"}
          </span>
          <div className="grow" />
          <button
            disabled={!!busy}
            aria-label="Close"
            className="plain"
            onClick={back}
          >
            <X />
          </button>
        </div>
        {!edit && !packet && (
          <>
            <div className="row">
              <h2>{w.name}</h2>
              {pencil({ kind: "project", name: w.name })}
              <div className="grow" />
              {w.documents.filter((d) => d.fields && !d.packet).length >= 2 && (
                <button
                  disabled={!!busy}
                  className="tinted"
                  onClick={() => build(true)}
                >
                  Build packet
                </button>
              )}
            </div>
            <p>
              {w.documents.length} PDF{w.documents.length === 1 ? "" : "s"} ·{" "}
              {count} interview{count === 1 ? "" : "s"}
            </p>
          </>
        )}
      </div>
      {!!messages.length && (
        <div role="alert" className="manager-error">
          <AlertCircle />
          <div>
            {messages.map((m, i) => (
              <div key={i}>{m}</div>
            ))}
          </div>
        </div>
      )}
      {busy && (
        <div className="manager-busy" role="status">
          <LoaderCircle className="spin" />
          {busy}…
        </div>
      )}
      {packet ? (
        <PacketBuilder {...{ w, open, back }} />
      ) : edit ? (
        <form
          className="manager-form"
          onSubmit={(e) => {
            e.preventDefault();
            const values = new FormData(e.currentTarget);
            const name = String(values.get("name")).trim();
            const copy = values.get("copy");
            perform("Saving", async () => {
              if (edit.kind === "new") {
                open(
                  await api(base + "/interviews", {
                    name,
                    document: edit.doc!.id,
                    copy_from: copy || null,
                  }),
                );
              } else {
                refresh(
                  await api(base + "/rename", {
                    name,
                    interview: edit.interview,
                    document: edit.kind === "PDF" ? edit.doc!.id : undefined,
                  }),
                );
                back();
              }
            });
          }}
        >
          <h2>
            {edit.kind === "new" ? "New interview" : "Rename " + edit.kind}
          </h2>
          {edit.kind === "new" && (
            <p>
              <FileText />
              {edit.doc!.name}
            </p>
          )}
          <label>
            {edit.kind === "new"
              ? "Interview"
              : edit.kind === "PDF"
                ? "PDF"
                : edit.kind === "project"
                  ? "Project"
                  : "Interview"}{" "}
            name
            <input
              maxLength={100}
              name="name"
              autoComplete="off"
              required
              pattern=".*\S.*"
              defaultValue={edit.name}
            />
          </label>
          {edit.kind === "new" && (
            <>
              <label>
                Start with
                <select name="copy">
                  <option value="">Original PDF fields</option>
                  {edit.doc!.interviews.map((i) => (
                    <option key={i.id} value={i.id}>
                      Copy mapping from {i.name} · r{i.rev}
                    </option>
                  ))}
                </select>
              </label>
              <p>
                Each interview has its own questions, answers, tests and
                approval. Copying a mapping starts a new draft.
              </p>
            </>
          )}
          <div className="row">
            <div className="grow" />
            <button disabled={!!busy} type="button" onClick={back}>
              Cancel
            </button>
            <button disabled={!!busy} className="primary">
              {edit.kind === "new" ? "Create interview" : "Save name"}
            </button>
          </div>
        </form>
      ) : (
        <>
          <div
            className={"manager-list" + (drag ? " dragging" : "")}
            onDragOver={(e) => {
              e.preventDefault();
              setDrag(true);
            }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDrag(false);
              add(Array.from(e.dataTransfer.files));
            }}
          >
            {w.documents.map((doc) => (
              <section
                key={doc.id}
                id={"doc-" + doc.id}
                className="manager-doc"
              >
                <div className="row document-heading">
                  <span className="doc-icon">
                    <FileText />
                  </span>
                  <div className="grow">
                    <b>{doc.name}</b>
                    {pencil({ kind: "PDF", name: doc.name, doc })}
                    <small>
                      {doc.pages} page{doc.pages === 1 ? "" : "s"} ·{" "}
                      {doc.fields} fields
                      {added === doc.id ? " · Just added" : ""}
                    </small>
                  </div>
                  {!!doc.fields && (
                    <button
                      disabled={!!busy}
                      className="new-interview"
                      onClick={() =>
                        begin({
                          kind: "new",
                          doc,
                          name: "Interview " + (doc.interviews.length + 1),
                        })
                      }
                    >
                      <Plus /> New interview
                    </button>
                  )}
                </div>
                {doc.interviews.map((i) => (
                  <div
                    key={i.id}
                    className={
                      "row entry" + (i.id === active ? " current" : "")
                    }
                  >
                    <button
                      className="plain grow"
                      disabled={!!busy}
                      onClick={() =>
                        i.id === active
                          ? close()
                          : perform("Opening interview", async () =>
                              open(await api("projects/" + i.id)),
                            )
                      }
                    >
                      <MessagesSquare />
                      <span className="grow">
                        {i.name}
                        <small>
                          Revision {i.rev} · {i.approved ? "Approved" : "Draft"}
                        </small>
                      </span>
                      {i.id === active ? <Check /> : <ChevronRight />}
                    </button>
                    {pencil({
                      kind: "interview",
                      name: i.name,
                      interview: i.id,
                    })}
                  </div>
                ))}
              </section>
            ))}
          </div>
          <div className="manager-foot row">
            <input
              type="file"
              hidden
              accept=".pdf,.jpg,.jpeg,.png,.zip"
              multiple
              ref={input}
              onChange={(e) => {
                add(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
            />
            <small className="grow">
              Each new PDF starts with its own interview.
            </small>
            <button
              disabled={!!busy}
              className="primary"
              onClick={() => input.current?.click()}
            >
              <UploadCloud /> Add PDFs
            </button>
          </div>
        </>
      )}
    </dialog>
  );
}
