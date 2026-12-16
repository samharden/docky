import { useEffect, useMemo, useState } from "react";
import { Modal } from "./AISettings";
import {
  api,
  compile,
  edit as applyEdit,
  initialize,
  type Answers,
  type Question,
  type Part,
  type Result,
} from "./types";
import type { Submission } from "./Submissions";
type Details = {
  questions: (Question & { options: string[]; multiline: boolean })[];
  answers: Answers | null;
  version: number;
  review: string;
  parts: Part[];
  corrected: boolean;
  pages: number;
  feedback?: string;
  issues: number;
};
export function Review({
  row,
  close,
  refresh,
}: {
  row: Submission;
  close: () => void;
  refresh: () => void;
}) {
  const url = "submissions/" + row.id,
    links = "projects/" + row.interview + "/links",
    pdf = "/api/" + links + "/" + row.id + "/pdf";
  const [data, set] = useState<Details>();
  const [editState, setEditState] = useState<Result | null>(null);
  const [mode, show] = useState<"view" | "edit" | "request">("view");
  const [page, turn] = useState(1);
  const [wordText, setWordText] = useState<string>();
  useEffect(() => {
    if (!row.word || !data) return;
    const controller = new AbortController();
    setWordText(undefined);
    api<{ text: string }>(
      links + "/" + row.id + "/pdf?page=1&v=" + data.version,
      undefined,
      controller.signal,
    )
      .then((result) => {
        if (!controller.signal.aborted) setWordText(result.text);
      })
      .catch(() => {
        if (!controller.signal.aborted)
          setWordText(
            "Preview unavailable. Download the Word document to review it.",
          );
      });
    return () => controller.abort();
  }, [row.word, row.id, links, data?.version]);
  const [note, write] = useState("");
  const [remote, setRemote] = useState(false);
  const [host, setHost] = useState<{ hosted: boolean; available: boolean }>();
  const [link, setLink] = useState("");
  const [error, fail] = useState("");
  const [busy, work] = useState(false);
  useEffect(() => {
    Promise.all([
      api<Details>(url),
      api<{ hosted: boolean; available: boolean }>(links),
    ])
      .then(([d, h]) => {
        set(d);
        setHost(h);
      })
      .catch((e) => fail(e.message));
  }, [url, links]);
  const plan = useMemo(
    () => (data ? compile(data.questions) : null),
    [data],
  );
  const active = useMemo(
    () => new Set(editState?.visible ?? []),
    [editState],
  );
  const values = editState?.answers ?? {};
  const locked = data && ["Approved", "Revised"].includes(data.review);
  async function act(decision: string) {
    if (!data || busy) return;
    work(true);
    fail("");
    try {
      const version = data.version;
      if (decision === "request") {
        const result = await api<{ url: string }>(links, {
          parent: row.id,
          revision: row.rev,
          version,
          feedback: note,
          public: remote,
        });
        setLink(new URL(result.url, location.href).href);
        set({ ...data, version: version + 1, review: "Changes requested" });
      } else {
        set(
          await api<Details>(url + "/" + decision, {
            version,
            answers:
              decision === "correct" && editState ? editState.answers : {},
          }),
        );
      }
      refresh();
      show("view");
    } catch (e) {
      fail((e as Error).message);
    } finally {
      work(false);
    }
  }
  return (
    <Modal
      wide
      close={() => {
        if (!busy) close();
      }}
      title={"Review · " + (row.submitter || row.interviewName)}
    >
      <div className="ai-body workflow">
        {data && (
          <>
            <div className="row wrap">
              <b className="grow">
                {row.documentName} · r{row.rev}
              </b>
              <em>{data.review}</em>
            </div>
            {data.feedback && (
              <p>Requested on the prior submission — {data.feedback}</p>
            )}
            {data.issues > 0 && (
              <p className="uncertain">
                Check the layout before approval · {data.issues} alerts
              </p>
            )}
            {link && (
              <label>
                Copy this private link now. Send it directly to the intended
                recipient. It expires in 24 hours.
                <input
                  aria-label="Revision link"
                  readOnly
                  onFocus={(e) => e.target.select()}
                  value={link}
                />
              </label>
            )}
            {mode === "view" ? (
              <>
                <div className="row wrap">
                  <a href={pdf}>Download {row.word ? "DOCX" : "PDF"}</a>
                  {data.corrected && (
                    <a href={pdf + "?original=true"}>
                      Original {row.word ? "DOCX" : "PDF"}
                    </a>
                  )}
                  {data.parts.map((part, i) => (
                    <a key={i} href={pdf + "?part=" + (i + 1)}>
                      {part.name}
                    </a>
                  ))}
                  {!row.word && (
                    <select
                      style={{ width: "auto" }}
                      aria-label="Preview page"
                      value={page}
                      onChange={(e) => turn(+e.target.value)}
                    >
                      {Array.from({ length: data.pages }, (_, i) => (
                        <option value={i + 1} key={i}>
                          Page {i + 1} of {data.pages}
                        </option>
                      ))}
                    </select>
                  )}
                </div>
                {!data.answers && (
                  <p>
                    This older submission has only a PDF. Revision requests
                    start blank.
                  </p>
                )}
                {row.word ? (
                  <div className="word-paper">
                    {wordText ?? "Loading Word preview…"}
                  </div>
                ) : (
                  <img
                    className="review-page"
                    alt={"Submitted PDF page " + page}
                    src={pdf + "?page=" + page + "&v=" + data.version}
                    onError={() =>
                      fail(
                        "Preview unavailable. Download the PDF to review it.",
                      )
                    }
                  />
                )}
              </>
            ) : mode === "request" ? (
              <>
                <p>
                  Make a one-time link to the same revision
                  {data.answers ? " with the saved answers filled in" : ""}.
                  Anyone with the link can read them. Creating a new link
                  replaces any outstanding request. No email is sent.
                </p>
                <label>
                  Changes for the recipient
                  <textarea
                    rows={5}
                    maxLength={1000}
                    value={note}
                    onChange={(e) => write(e.target.value)}
                  />
                </label>
                {!host?.hosted && (
                  <label>
                    <input
                      type="checkbox"
                      disabled={!host?.available}
                      checked={remote}
                      onChange={(e) => setRemote(e.target.checked)}
                    />{" "}
                    Use a temporary Cloudflare internet link. Otherwise it opens
                    on this Mac only.
                  </label>
                )}
              </>
            ) : (
              <>
                <p>
                  Corrections create a new copy. The original document stays
                  available.
                </p>
                {data.questions
                  .filter((q) => active.has(q.id))
                  .map((q) => {
                    const value = String(values[q.id] ?? "");
                    const update = (v: string | boolean) => {
                      if (!plan || !editState) return;
                      setEditState(
                        applyEdit(plan, editState, q.id, v, {
                          applyDefaults: false,
                        }),
                      );
                    };
                    return (
                      <label key={q.id}>
                        <small>{q.group}</small>
                        {q.prompt}
                        {q.required ? " *" : ""}
                        {q.type === "check" ? (
                          <input
                            type="checkbox"
                            checked={!!values[q.id]}
                            onChange={(e) => update(e.target.checked)}
                          />
                        ) : q.type === "choice" || q.options?.length ? (
                          <select
                            value={value}
                            onChange={(e) => update(e.target.value)}
                          >
                            <option value="">Select…</option>
                            {q.options.map((v) => (
                              <option key={v}>{v}</option>
                            ))}
                          </select>
                        ) : q.multiline ? (
                          <textarea
                            rows={5}
                            value={value}
                            onChange={(e) => update(e.target.value)}
                          />
                        ) : (
                          <input
                            type={q.format === "date" ? "date" : "text"}
                            value={value}
                            onChange={(e) => update(e.target.value)}
                          />
                        )}
                      </label>
                    );
                  })}
              </>
            )}
          </>
        )}
      </div>
      <div className="ai-foot">
        {error && (
          <p className="ai-error" role="alert">
            {error}
          </p>
        )}
        {data && !locked && data.review === "Changes requested" && (
          <small>
            Saving edits or approving will revoke the outstanding revision link.
          </small>
        )}
        <div className="row wrap">
          {!data || locked || link ? (
            <button onClick={close}>Close</button>
          ) : mode === "view" ? (
            <>
              {data.answers && (
                <button
                  onClick={() => {
                    if (plan) {
                      setEditState(
                        initialize(plan, {
                          mode: "snapshot",
                          answers: data.answers!,
                        }),
                      );
                    }
                    show("edit");
                  }}
                  disabled={busy}
                >
                  Edit answers
                </button>
              )}
              <button disabled={busy} onClick={() => show("request")}>
                Request changes
              </button>
              <div className="grow" />
              <button
                className="primary"
                disabled={busy}
                onClick={() => act("approve")}
              >
                Approve submission
              </button>
            </>
          ) : (
            <>
              <button
                disabled={busy}
                onClick={() => {
                  show("view");
                  fail("");
                }}
              >
                Cancel
              </button>
              <button
                disabled={busy || (mode === "request" && !note.trim())}
                className="primary"
                onClick={() => act(mode === "edit" ? "correct" : "request")}
              >
                {busy
                  ? "Saving…"
                  : mode === "edit"
                    ? "Save corrections"
                    : "Create revision link"}
              </button>
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}
