import { useState, type ReactNode } from "react";
import {
  ChevronRight,
  FileEdit,
  FolderOpen,
  ListChecks,
  MessagesSquare,
  PackageOpen,
  Workflow,
} from "lucide-react";
import { Modal } from "./AISettings";
import { SignOut } from "./OwnerGate";
import { createWordProject } from "./ProjectFiles";
import { WordEditor } from "./WordEditor";
import type { WordDraft } from "./WordTemplate";
import type { Project } from "./types";

const disabledTabs = [
  ["Map fields", Workflow],
  ["Interview", MessagesSquare],
  ["Tests", ListChecks],
  ["Export", PackageOpen],
] as const;

export function WordDraftStudio({
  draft,
  brand,
  onSaved,
  onCancel,
}: {
  draft: WordDraft;
  brand: ReactNode;
  onSaved: (project: Project) => void;
  onCancel: () => void;
}) {
  const [zoom, setZoom] = useState(100);
  const [preview, setPreview] = useState(true);
  const [dirty, setDirty] = useState(false);
  const [headerName, setHeaderName] = useState(draft.name);
  const [confirmLeave, setConfirmLeave] = useState(false);

  return (
    <div className={"studio " + (preview ? "showpdf" : "")}>
      {confirmLeave && (
        <Modal
          title="Discard unsaved document draft?"
          close={() => setConfirmLeave(false)}
        >
          <div className="ai-body">
            <p>
              This draft has not been saved yet. Leaving now will discard your
              document and questions.
            </p>
            <div className="row wrap">
              <div className="grow" />
              <button autoFocus onClick={() => setConfirmLeave(false)}>
                Keep editing
              </button>
              <button
                className="destructive"
                onClick={() => {
                  setConfirmLeave(false);
                  onCancel();
                }}
              >
                Discard draft
              </button>
            </div>
          </div>
        </Modal>
      )}
      <header>
        <div className="bar">
          <div
            onClickCapture={(e) => {
              if (dirty) {
                e.stopPropagation();
                e.preventDefault();
                setConfirmLeave(true);
              } else {
                e.stopPropagation();
                e.preventDefault();
                onCancel();
              }
            }}
          >
            {brand}
          </div>
          <ChevronRight className="crumb" />
          <span className="project-switch plain row">
            <FolderOpen />
            <span className="docname">{headerName || "Untitled document"}</span>
          </span>
          <div className="active-interview">
            <b>New Word draft</b>
            <small>Unsaved in memory</small>
          </div>
          <div className="grow" />
          <SignOut />
        </div>
      </header>
      <div className="tabs">
        <button type="button" className="active">
          <FileEdit />
          Edit document
        </button>
        {disabledTabs.map(([label, Icon]) => (
          <button key={label} type="button" disabled>
            <Icon />
            {label}
          </button>
        ))}
        <div className="grow" />
        <small>New draft · Not saved yet</small>
        <button
          type="button"
          className="mobile"
          onClick={() => setPreview(!preview)}
        >
          {preview ? "Panel" : "Word"}
        </button>
      </div>
      <div className="workspace">
        <WordEditor
          mode="create"
          initialName={draft.name}
          initialDoc={draft.doc}
          warnings={draft.warnings}
          zoom={zoom}
          setZoom={setZoom}
          onDirtyChange={setDirty}
          onNameChange={setHeaderName}
          onRevealDoc={() => setPreview(true)}
          onCancel={onCancel}
          onSave={async ({ name, blob, meta }) => {
            const filename =
              (name.trim().replace(/\.docx$/i, "").trim() || "Untitled") +
              ".docx";
            const file = new File([blob], filename, { type: blob.type });
            const saved = await createWordProject(file, meta);
            onSaved(saved);
          }}
        />
      </div>
    </div>
  );
}
