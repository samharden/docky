import { useEffect, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Download,
  FileCheck2,
  Inbox,
  RefreshCw,
  Search,
  AlertTriangle,
} from "lucide-react";
import { api } from "./types";

import { Review } from "./Review";
export type Submission = {
  word?: boolean;
  review: string;
  parent?: string;
  id: string;
  interview: string;
  workspace: string;
  project: string;
  documentName: string;
  interviewName: string;
  rev: number;
  submitted: number;
  submitter: string | null;
  label: string;
  issues: number;
};

const date = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "numeric",
  year: "numeric",
});
const time = new Intl.DateTimeFormat(undefined, {
  hour: "numeric",
  minute: "2-digit",
  timeZoneName: "short",
});

export function Submissions() {
  const [selected, select] = useState<Submission>();
  const [records, setRecords] = useState<Submission[]>();
  const [query, setQuery] = useState("");
  const [project, setProject] = useState("");
  const [oldest, setOldest] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let fetching = false;
    async function load() {
      if (fetching) return;
      fetching = true;
      try {
        const rows = await api<Submission[]>(
          "submissions",
          undefined,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setRecords(rows);
        setError("");
        setProject((prev) =>
          rows.some((s) => s.workspace === prev) ? prev : "",
        );
      } catch (e) {
        if (!controller.signal.aborted) setError((e as Error).message);
      } finally {
        fetching = false;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    function update() {
      if (!document.hidden) void load();
    }
    void load();
    const timer = setInterval(update, 15000);
    document.addEventListener("visibilitychange", update);
    return () => {
      controller.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", update);
    };
  }, [refresh]);
  const rows = records ?? [];
  const projects = [...new Map(rows.map((r) => [r.workspace, r.project]))].sort(
    (a, b) => a[1].localeCompare(b[1]),
  );
  const search = query.trim().toLowerCase();
  const shown = rows.filter(
    (r) =>
      (!project || r.workspace === project) &&
      (!search ||
        [r.submitter, r.project, r.documentName, r.interviewName, r.label]
          .join(" ")
          .toLowerCase()
          .includes(search)),
  );
  if (oldest) shown.reverse();
  const SortIcon = oldest ? ArrowUp : ArrowDown;
  return (
    <main className="shell library submissions">
      {selected && (
        <Review
          row={selected}
          close={() => select(undefined)}
          refresh={() => setRefresh((n) => n + 1)}
        />
      )}
      <div className="row wrap">
        <h1 className="grow">Submissions</h1>
        <button
          disabled={loading}
          onClick={() => {
            setLoading(true);
            setRefresh((r) => r + 1);
          }}
          aria-label="Refresh submissions"
        >
          <RefreshCw className={loading ? "spin" : ""} />
          Refresh
        </button>
      </div>
      <p>
        Completed forms from all projects. Names are provided by the people
        submitting them.
      </p>
      {error && (
        <p className="ai-error" role="alert">
          Couldn’t refresh submissions. {error}
        </p>
      )}
      {!records && loading && <p role="status">Loading completed forms…</p>}
      {records &&
        (rows.length === 0 ? (
          <section className="submission-empty">
            <Inbox />
            <h2>No submissions yet</h2>
            <p>
              Open an interview and select <b>Share</b> to create a magic link.
              Completed documents will appear here.
            </p>
          </section>
        ) : (
          <>
            <div className="submission-controls">
              <div className="search">
                <Search />
                <input
                  type="search"
                  aria-label="Search submissions"
                  placeholder="Search names, forms or private notes"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
              <select
                aria-label="Filter by project"
                value={project}
                onChange={(e) => setProject(e.target.value)}
              >
                <option value="">All projects</option>
                {projects.map(([id, name]) => (
                  <option key={id} value={id}>
                    {name}
                    {projects.some(
                      ([other, title]) => title === name && other !== id,
                    )
                      ? " · " + id.slice(0, 6)
                      : ""}
                  </option>
                ))}
              </select>
            </div>
            <div className="row submission-count">
              <strong className="grow" role="status">
                {shown.length === rows.length
                  ? rows.length
                  : shown.length + " of " + rows.length}{" "}
                {rows.length === 1 ? "submission" : "submissions"}
              </strong>
              {(query || project) && (
                <button
                  className="plain"
                  onClick={() => {
                    setQuery("");
                    setProject("");
                  }}
                >
                  Clear filters
                </button>
              )}
              <button className="plain" onClick={() => setOldest(!oldest)}>
                <SortIcon />
                {oldest ? "Oldest first" : "Newest first"}
              </button>
            </div>
            {!shown.length ? (
              <section className="submission-empty">
                <Search />
                <h2>No matching forms</h2>
                <p>Try another name or clear your filters.</p>
              </section>
            ) : (
              <div className="submission-list">
                <div
                  className="submission-grid submission-head"
                  aria-hidden="true"
                >
                  <span>Submitted by</span>
                  <span>Project &amp; form</span>
                  <span>Submitted</span>
                  <span>Document</span>
                </div>
                {shown.map((r) => {
                  const submitted = new Date(r.submitted * 1000);
                  const name = r.submitter || "Name not recorded";
                  return (
                    <article key={r.id} className="submission-grid">
                      <div className="submission-author">
                        <b>{name}</b>
                        <small>
                          {r.parent ? "Resubmitted · " : ""}
                          {r.review}
                        </small>
                        {r.label && <small>Private note · {r.label}</small>}
                      </div>
                      <div className="submission-form">
                        <b>{r.project}</b>
                        <small>{r.documentName}</small>
                        <small>
                          {r.interviewName} · r{r.rev}
                        </small>
                        {!!r.issues && (
                          <small className="uncertain">
                            <AlertTriangle /> Check layout · {r.issues}{" "}
                            {r.issues === 1 ? "alert" : "alerts"}
                          </small>
                        )}
                      </div>
                      <time
                        dateTime={submitted.toISOString()}
                        title={submitted.toLocaleString()}
                      >
                        {date.format(submitted)}
                        <small>{time.format(submitted)}</small>
                      </time>
                      <div className="workflow-actions">
                        <button onClick={() => select(r)}>Review</button>
                        <a
                          className="button"
                          download
                          href={
                            "/api/projects/" +
                            r.interview +
                            "/links/" +
                            r.id +
                            "/pdf"
                          }
                          aria-label={
                            (r.word
                              ? "Download DOCX for "
                              : "Download PDF for ") +
                            name +
                            " · " +
                            r.documentName
                          }
                        >
                          <Download />
                          {r.word ? "DOCX" : "PDF"}
                        </a>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
            <footer>
              <FileCheck2 /> Times are shown in your local time zone. This list
              refreshes automatically.
            </footer>
          </>
        ))}
    </main>
  );
}
