import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  FileDown,
  FileEdit,
  FilePlus2,
  FileText,
  UploadCloud,
} from "lucide-react";
import { Modal } from "./AISettings";
import {
  createWord,
  openWord,
  parseWordForEditing,
  plainTextToWordDoc,
  type ParsedWordResult,
  type WordDocModel,
} from "./word";
import { type Answers, type Question } from "./types";

export const APPOINTMENT_SAMPLE =
  "Dear {{ full_name }},\n\nYour appointment is scheduled for {{ appointment_date }}.\n\nPlease bring a photo ID for {{ full_name }}.";

export type WordDraft = {
  name: string;
  doc: WordDocModel;
  warnings?: string[];
};

export function WordTemplate({
  close,
  initial,
  save,
  openEditor,
  hosted,
  questions,
  answers,
}: {
  close: () => void;
  initial?: File;
  save?: (file: File) => Promise<void>;
  openEditor?: (draft: WordDraft) => void;
  hosted?: boolean;
  questions?: Question[];
  answers?: Answers;
}) {
  const [name, setName] = useState(
    initial?.name.replace(/\.docx$/i, "") ?? "Appointment letter",
  );
  const [text, setText] = useState(APPOINTMENT_SAMPLE);
  const [doc, setDoc] = useState<ReturnType<typeof openWord>>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [values, setValues] = useState(new Map<string, string>());
  const file = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState(initial);
  const [parsedFile, setParsedFile] = useState<ParsedWordResult | null>(null);

  const maxBytes = (project: boolean) =>
    project && hosted ? 4000000 : 8 * 1024 * 1024;

  // When a .docx file is selected in launcher mode, inspect it locally for editability
  useEffect(() => {
    if (!selected || !openEditor) {
      setParsedFile(null);
      return;
    }
    let cancelled = false;
    setBusy(true);
    setError("");
    setParsedFile(null);
    (async () => {
      try {
        if (selected.size > maxBytes(true)) {
          throw Error(
            hosted
              ? "Hosted templates must be under 4 MB."
              : "Use a Word template under 8 MB.",
          );
        }
        const bytes = new Uint8Array(await selected.arrayBuffer());
        const result = parseWordForEditing(bytes);
        if (!cancelled) setParsedFile(result);
      } catch (err) {
        if (!cancelled) setError((err as Error).message);
      } finally {
        if (!cancelled) setBusy(false);
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected, openEditor, hosted]);

  function useTemplate(template: ReturnType<typeof openWord>) {
    setValues(new Map());
    setDoc(template);
    setError("");
  }

  async function prepare(project = false) {
    setError("");
    setBusy(true);
    try {
      if (selected && selected.size > maxBytes(project))
        throw Error(
          project && hosted
            ? "Hosted templates must be under 4 MB."
            : "Use a Word template under 8 MB.",
        );
      if (project && save) {
        const blank = selected ?? createWord(text).blob();
        await save(
          new File([blank], name.trim().replace(/\.docx$/i, "") + ".docx", {
            type: blank.type,
          }),
        );
      } else
        useTemplate(
          selected
            ? openWord(new Uint8Array(await selected.arrayBuffer()))
            : createWord(text),
        );
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const ready = doc?.keys.every((k) => values.get(k)?.trim());

  return (
    <Modal
      title="Word templates"
      close={() => {
        if (!busy) close();
      }}
      wide
    >
      <div className="ai-body word-body">
        {!doc ? (
          <>
            <input
              type="file"
              hidden
              ref={file}
              accept=".docx"
              aria-label="Open Word file"
              onChange={(e) => {
                if (e.target.files?.[0]) {
                  setName(e.target.files[0].name.replace(/\.docx$/i, ""));
                  setSelected(e.target.files[0]);
                  setError("");
                }
                e.target.value = "";
              }}
            />

            {openEditor ? (
              <>
                <p>
                  Start in Docky’s Word editor to write, format and insert
                  interview fields directly on the page—or use Quick fill in
                  your browser without creating a project.
                </p>

                {!selected ? (
                  <>
                    <div className="word-launcher-grid">
                      <button
                        type="button"
                        className="word-starter"
                        disabled={busy}
                        onClick={() =>
                          openEditor({
                            name: "Untitled document",
                            doc: plainTextToWordDoc(""),
                          })
                        }
                      >
                        <span className="tile">
                          <FilePlus2 />
                        </span>
                        <span className="grow">
                          <b>Blank document</b>
                          <small>
                            Start with an empty page and add fields as you write
                          </small>
                        </span>
                      </button>
                      <button
                        type="button"
                        className="word-starter"
                        disabled={busy}
                        onClick={() =>
                          openEditor({
                            name: "Appointment letter",
                            doc: plainTextToWordDoc(APPOINTMENT_SAMPLE),
                          })
                        }
                      >
                        <span className="tile mint">
                          <FileEdit />
                        </span>
                        <span className="grow">
                          <b>Appointment letter example</b>
                          <small>
                            2 questions · 3 locations · Ready to edit and test
                          </small>
                        </span>
                      </button>
                      <button
                        type="button"
                        className="word-starter"
                        disabled={busy}
                        onClick={() => file.current?.click()}
                      >
                        <span className="tile">
                          <UploadCloud />
                        </span>
                        <span className="grow">
                          <b>Open .docx</b>
                          <small>
                            Edit a simple Word file or import as-is · up to{" "}
                            {hosted ? 4 : 8} MB
                          </small>
                        </span>
                      </button>
                    </div>

                    <div className="word-quickfill-section">
                      <div className="row wrap">
                        <strong>Quick fill in browser</strong>
                        <small>
                          Stays on this device · No upload or saved project
                        </small>
                      </div>
                      <label>
                        Template text
                        <textarea
                          rows={5}
                          maxLength={50000}
                          value={text}
                          onChange={(e) => setText(e.target.value)}
                        />
                      </label>
                    </div>
                  </>
                ) : (
                  <div className="card word-selected-file">
                    <div className="row wrap">
                      <FileText />
                      <strong className="grow">{selected.name}</strong>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          setSelected(undefined);
                          setParsedFile(null);
                          setError("");
                        }}
                      >
                        Choose another
                      </button>
                    </div>
                    {parsedFile && !parsedFile.editable && (
                      <div className="notice word-unsupported-notice">
                        <b>
                          <AlertTriangle /> Cannot edit this DOCX faithfully
                        </b>
                        <p>
                          This file uses Word features that Docky’s lightweight
                          editor cannot edit without changing layout:
                        </p>
                        <ul>
                          {parsedFile.reasons.map((r) => (
                            <li key={r}>{r}</li>
                          ))}
                        </ul>
                        <p>
                          You can import the untouched original directly to Map
                          fields (keeping all original formatting for filling
                          and downloads), or explicitly open a simplified
                          editable copy.
                        </p>
                      </div>
                    )}
                    {parsedFile && parsedFile.editable && (
                      <>
                        {parsedFile.warnings.map((w) => (
                          <small key={w}>{w}</small>
                        ))}
                        <p>
                          Ready to edit in Docky’s Word editor, or use Quick
                          fill without saving a project.
                        </p>
                      </>
                    )}
                  </div>
                )}
              </>
            ) : (
              <>
                <p>
                  Write a reusable document here or open a trusted Word
                  template. Wrap a name in double braces, like{" "}
                  <code>{"{{ full_name }}"}</code>. Repeated fields share one
                  answer.
                </p>
                <div className="row wrap">
                  <button onClick={() => file.current?.click()}>
                    <UploadCloud />
                    Open .docx
                  </button>
                  {selected ? (
                    <>
                      <strong>{selected.name}</strong>
                      <button
                        onClick={() => {
                          setSelected(undefined);
                          setError("");
                        }}
                      >
                        Write instead
                      </button>
                    </>
                  ) : (
                    <small>
                      Simple placeholders · up to {hosted ? 4 : 8} MB
                    </small>
                  )}
                </div>
                {!selected && (
                  <label>
                    Template text
                    <textarea
                      rows={8}
                      maxLength={50000}
                      value={text}
                      onChange={(e) => setText(e.target.value)}
                    />
                  </label>
                )}
                <p>
                  Quick fill stays in your browser. Download the template before
                  closing.
                </p>
              </>
            )}
          </>
        ) : (
          <>
            <div className="row wrap">
              <strong>
                {doc.keys.length}{" "}
                {doc.keys.length === 1 ? "question" : "questions"}
              </strong>
              <div className="grow" />
              <button onClick={() => doc.download()}>
                <FileDown />
                Save blank template
              </button>
            </div>
            <div className="word-columns">
              <div>
                {doc.keys.map((k) => (
                  <label key={k}>
                    {k.replaceAll("_", " ")}
                    {questions && (
                      <select
                        aria-label={"Use interview answer for " + k}
                        value=""
                        onChange={(e) => {
                          const qid = e.target.value;
                          const a = answers?.[qid];
                          if (a !== undefined)
                            setValues(
                              new Map(values).set(
                                k,
                                typeof a === "boolean"
                                  ? a
                                    ? "Yes"
                                    : "No"
                                  : a,
                              ),
                            );
                        }}
                      >
                        <option value="">Copy an interview answer…</option>
                        {questions
                          .filter(
                            (q) =>
                              answers?.[q.id] !== undefined &&
                              answers?.[q.id] !== "",
                          )
                          .map((q) => (
                            <option key={q.id} value={q.id}>
                              {q.prompt}
                            </option>
                          ))}
                      </select>
                    )}
                    <input
                      aria-label={k.replaceAll("_", " ")}
                      maxLength={1500}
                      value={values.get(k) ?? ""}
                      onChange={(e) =>
                        setValues(new Map(values).set(k, e.target.value))
                      }
                    />
                  </label>
                ))}
              </div>
              <div>
                <h3>Text preview</h3>
                <div className="word-paper">{doc.preview(values)}</div>
                <small>
                  First 500 paragraphs. Check the final layout in Word.
                </small>
              </div>
            </div>
          </>
        )}
      </div>
      {error && (
        <div role="alert" className="ai-error word-error">
          {error}
        </div>
      )}
      <div className="ai-foot row wrap">
        {doc && (
          <button
            onClick={() => {
              setDoc(undefined);
              setError("");
            }}
          >
            Back to template
          </button>
        )}
        <div className="grow" />
        {doc ? (
          <button
            className="primary"
            disabled={!ready}
            onClick={() => doc.download(values)}
          >
            <FileDown />
            Download filled Word file
          </button>
        ) : openEditor ? (
          selected ? (
            <>
              <button disabled={busy} onClick={() => prepare(false)}>
                Quick fill
              </button>
              {parsedFile && !parsedFile.editable ? (
                <>
                  <button
                    disabled={busy}
                    onClick={() =>
                      openEditor({
                        name: name.trim() || "Untitled document",
                        doc: parsedFile.simplified,
                        warnings: [
                          "Simplified editable copy — complex original formatting was not carried over.",
                        ],
                      })
                    }
                  >
                    Open simplified copy
                  </button>
                  {save && (
                    <button
                      className="primary"
                      disabled={busy}
                      onClick={() => prepare(true)}
                    >
                      {busy ? "Importing…" : "Import as-is to Map fields"}
                    </button>
                  )}
                </>
              ) : (
                <button
                  className="primary"
                  disabled={busy || !parsedFile?.editable}
                  onClick={() => {
                    if (parsedFile?.editable) {
                      openEditor({
                        name: name.trim() || "Untitled document",
                        doc: parsedFile.doc,
                        warnings: parsedFile.warnings,
                      });
                    }
                  }}
                >
                  Open in editor
                </button>
              )}
            </>
          ) : (
            <button disabled={busy} onClick={() => prepare(false)}>
              Quick fill
            </button>
          )
        ) : (
          <button
            className="primary"
            disabled={busy}
            onClick={() => prepare(false)}
          >
            Build interview
          </button>
        )}
      </div>
    </Modal>
  );
}
