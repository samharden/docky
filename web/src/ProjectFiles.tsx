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
import {
  api,
  type Project,
  type Workspace,
  type DocumentEntry,
  type WordEditIntent,
} from "./types";

export type WordReviseOpStatus = {
  status: "committed" | "not_found" | "unknown";
  certain: boolean;
  bootId?: string;
  projectId?: string;
  revision?: number;
  name?: string;
  mode?: "replace" | "copy";
};

export async function checkWordCapability(
  options:
    | boolean
    | { requireEditor?: boolean; requireRevisionHistory?: boolean } = false,
): Promise<{ bootId?: string; hosted?: boolean }> {
  const requireEditor =
    typeof options === "boolean" ? options : Boolean(options.requireEditor);
  const requireRevisionHistory =
    typeof options === "boolean"
      ? false
      : Boolean(options.requireRevisionHistory);
  // The local server can serve a rebuilt UI while still running older Python
  // code. Recheck on retry so a server restart doesn't cost the author a draft.
  const server = await api<{
    wordInterviews?: boolean;
    wordEditor?: boolean;
    wordRevisionHistory?: number;
    bootId?: string;
    hosted?: boolean;
  }>("health");
  const hasHistory =
    typeof server.wordRevisionHistory === "number" &&
    server.wordRevisionHistory >= 1;
  if (
    !server.wordInterviews ||
    (requireEditor && !server.wordEditor) ||
    (requireRevisionHistory && !hasHistory)
  ) {
    if (requireRevisionHistory && server.wordEditor && !hasHistory) {
      throw Error(
        server.hosted
          ? "This server needs an update or schema upgrade before in-place Word saves or source-changing restores can preserve history. Keep this window open, save as a copy, or retry after the update."
          : "The running Docky server needs an update or schema upgrade before in-place Word saves or source-changing restores can preserve history. Keep this window open, restart Docky with ./start (or run upgrade-schema), then try again.",
      );
    }
    throw Error(
      server.hosted
        ? "This server needs an update to save Word interviews. Keep this window open and retry after the update."
        : "The running Docky server needs an update to save Word edits. Keep this window open, restart Docky with ./start, then try again.",
    );
  }
  return { bootId: server.bootId, hosted: server.hosted };
}

export async function createWordProject(
  file: File,
  meta?: unknown,
  workspace?: string,
): Promise<Project> {
  await checkWordCapability({ requireEditor: meta !== undefined });
  const form = new FormData();
  form.append("file", file);
  if (meta !== undefined) form.append("meta", JSON.stringify(meta));
  return api<Project>(
    "projects" + (workspace ? "?workspace=" + workspace : ""),
    form,
  );
}

export async function checkWordReviseOperation(
  pid: string,
  operationId: string,
): Promise<WordReviseOpStatus> {
  return api<WordReviseOpStatus>(
    `projects/${pid}/revise-word/${encodeURIComponent(operationId)}`,
  );
}

export async function reviseWordProject(
  pid: string,
  revision: number,
  workspace: string,
  file: File,
  meta?: unknown,
  options?: {
    mode?: "replace" | "copy";
    name?: string;
    intent?: WordEditIntent;
    sourceHash?: string;
    document?: string;
    operationId?: string;
    onBootId?: (bootId?: string) => void;
    onRequestSent?: () => void;
  },
): Promise<Project> {
  const intent: WordEditIntent = options?.intent ?? "simplified-copy";
  const effectiveMode: "replace" | "copy" =
    options?.mode === "replace" && intent === "original" ? "replace" : "copy";
  const cap = await checkWordCapability({
    requireEditor: true,
    requireRevisionHistory: effectiveMode === "replace",
  });
  options?.onBootId?.(cap.bootId);
  const form = new FormData();
  form.append("file", file);
  form.append("revision", String(revision));
  form.append("workspace", workspace);
  form.append("mode", effectiveMode);
  form.append("intent", intent);
  if (meta !== undefined) form.append("meta", JSON.stringify(meta));
  if (options?.name) form.append("name", options.name);
  if (options?.sourceHash) form.append("source_hash", options.sourceHash);
  if (options?.document) form.append("document", options.document);
  if (options?.operationId) form.append("operation_id", options.operationId);
  options?.onRequestSent?.();
  return api<Project>(`projects/${pid}/revise-word`, form);
}

export async function restoreProjectRevision(
  pid: string,
  revision: number,
  targetRev: number,
  options?: {
    isWord?: boolean;
    sourceChanged?: boolean;
    mode?: "restore" | "copy";
    name?: string;
  },
): Promise<Project> {
  const mode = options?.mode ?? "restore";
  if (options?.isWord && (options?.sourceChanged || mode === "copy")) {
    await checkWordCapability({ requireRevisionHistory: true });
  }
  const body: Record<string, unknown> = {
    revision,
    restore: targetRev,
  };
  if (mode === "copy") {
    body.mode = "copy";
    if (options?.name) body.name = options.name;
  }
  return api<Project>(`projects/${pid}/restore`, body);
}

export async function uploadFiles(
  files: File[],
  workspace?: string,
  progress?: (message: string) => void,
) {
  let first: Project | undefined;
  const errors: string[] = [];
  if (files.some((file) => /\.docx$/i.test(file.name))) {
    await checkWordCapability();
  }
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
    throw Error(
      errors.join(" · ") || "Choose a PDF, Word template, scan or package.",
    );
  return { first, errors };
}

export type Manager = { data: Workspace; rename?: boolean; errors?: string[] };
type Edit = {
  kind: "project" | "Word template" | "PDF" | "interview" | "new";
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
              {w.documents.filter((d) => d.fields && !d.packet && !d.word)
                .length >= 2 && (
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
              {w.documents.length}{" "}
              {w.documents.some((d) => d.word) ? "document" : "PDF"}
              {w.documents.length === 1 ? "" : "s"} · {count} interview
              {count === 1 ? "" : "s"}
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
                    document:
                      edit.kind === "PDF" || edit.kind === "Word template"
                        ? edit.doc!.id
                        : undefined,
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
              : edit.kind === "PDF" || edit.kind === "Word template"
                ? edit.kind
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
                  <option value="">
                    Original {edit.doc?.word ? "Word" : "PDF"} fields
                  </option>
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
                    {pencil({
                      kind: doc.word ? "Word template" : "PDF",
                      name: doc.name,
                      doc,
                    })}
                    <small>
                      {doc.word
                        ? "Word template"
                        : doc.pages +
                          (doc.pages === 1 ? " page" : " pages")}{" "}
                      · {doc.fields} fields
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
              accept=".pdf,.jpg,.jpeg,.png,.zip,.docx"
              multiple
              ref={input}
              onChange={(e) => {
                add(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
            />
            <small className="grow">
              Add a PDF or Word template to start another interview.
            </small>
            <button
              disabled={!!busy}
              className="primary"
              onClick={() => input.current?.click()}
            >
              <UploadCloud /> Add PDFs or Word files
            </button>
          </div>
        </>
      )}
    </dialog>
  );
}
