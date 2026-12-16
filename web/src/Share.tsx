import { useEffect, useState } from "react";
import {
  Copy,
  Download,
  Link2,
  RefreshCw,
  Globe,
  Monitor,
  LoaderCircle,
} from "lucide-react";
import { Modal } from "./AISettings";
import { api, type Project } from "./types";

type LinkInfo = {
  id: string;
  rev: number;
  label: string;
  public: boolean;
  created: number;
  expires: number;
  status: string;
  submitted: number | null;
  submitter: string | null;
  issues: number;
};
type List = {
  hosted?: boolean;
  available: boolean;
  running: boolean;
  links: LinkInfo[];
};
export function Share({ p, close }: { p: Project; close: () => void }) {
  const url = "projects/" + p.id + "/links";
  const [data, setData] = useState<List>();
  const [link, setLink] = useState("");
  const [error, setError] = useState("");
  const [remote, setRemote] = useState(false);
  const [label, setLabel] = useState("");
  const [hours, setHours] = useState(24);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [stop, setStop] = useState(false);
  async function reload() {
    setData(await api<List>(url));
  }
  useEffect(() => {
    const load = () => reload().catch((e) => setError(e.message));
    void load();
    const timer = setInterval(load, 8000);
    return () => clearInterval(timer);
  }, [url]);
  async function act(path: string, body: unknown = {}) {
    setError("");
    setBusy(true);
    setCopied(false);
    setStop(false);
    try {
      const result = await api<{ url?: string }>(path, body);
      setLink(result.url ? new URL(result.url, location.origin).href : "");
      if (result.url) setLabel("");
      await reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title="Share interview"
      close={() => {
        if (!busy) close();
      }}
    >
      <div className="ai-body share-body">
        <div className="row">
          <b className="grow">{p.interviewName}</b>
          <em>
            {p.approved ? "Approved" : "Draft"} · r{p.revision}
          </em>
        </div>
        {error && (
          <div className="ai-error" role="alert">
            {error}
          </div>
        )}
        {p.blockers.length ? (
          <div className="ai-meter">Before sharing, {p.blockers.join(" ")}</div>
        ) : link ? (
          <div className="created-link">
            <p>
              <b>
                {data?.hosted
                  ? "Private link ready"
                  : remote
                    ? "Internet link ready"
                    : "Test link for this Mac"}
              </b>
            </p>
            <small>
              Copy this link now. Anyone with it can read saved answers and
              submit once. Keep it private.
            </small>
            <input
              aria-label="Magic link"
              readOnly
              value={link}
              onFocus={(e) => e.target.select()}
            />
            <div className="row wrap ai-controls">
              <button
                className="primary"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(link);
                    setCopied(true);
                  } catch {
                    setError("Select the link above and copy it manually.");
                  }
                }}
              >
                <Copy />
                {copied ? "Copied" : "Copy link"}
              </button>
              {!remote && (
                <a href={link} target="_blank" rel="noreferrer">
                  Test in new tab
                </a>
              )}
              <button
                className="plain"
                onClick={() => {
                  setLink("");
                  setCopied(false);
                }}
              >
                New link
              </button>
            </div>
          </div>
        ) : (
          <>
            <p>
              One recipient per link. Anyone with this link can resume saved
              answers and submit once. You’ll receive the completed{" "}
              {p.word ? "Word document" : "PDF"} here.
            </p>
            {p.word && (
              <p className="ai-meter">
                Recipients can download the filled Word file, including its
                formatting and document properties. Use a clean blank template
                without private metadata.
              </p>
            )}
            {!data?.hosted && (
              <div className="row wrap">
                <button
                  aria-pressed={!remote}
                  className={!remote ? "tinted" : ""}
                  disabled={busy}
                  onClick={() => setRemote(false)}
                >
                  <Monitor />
                  Local test
                </button>
                <button
                  aria-pressed={remote}
                  className={remote ? "tinted" : ""}
                  disabled={busy}
                  onClick={() => setRemote(true)}
                >
                  <Globe />
                  Internet link
                </button>
              </div>
            )}
            <p className="ai-meter">
              {data?.hosted
                ? "This link opens the recipient form on this site. Keep it private."
                : remote
                  ? "Starts a temporary Cloudflare tunnel to the recipient form. Form pages and answers travel through Cloudflare. Keep this Mac awake and Docky running. Restarting ends internet links."
                  : "Opens only on this Mac. Use an internet link to invite someone on another device."}{" "}
              Use fictional information only.
            </p>
            {remote && data && !data.available && (
              <div className="ai-error">
                Install cloudflared to create internet links.
              </div>
            )}
            <label>
              Private note (optional)
              <input
                value={label}
                maxLength={60}
                disabled={busy}
                placeholder="e.g. Test invitation 1"
                onChange={(e) => setLabel(e.target.value)}
              />
            </label>
            <label>
              Expires in
              <select
                value={hours}
                disabled={busy}
                onChange={(e) => setHours(+e.target.value)}
              >
                <option value="1">1 hour</option>
                <option value="24">24 hours</option>
                <option value="72">3 days</option>
                <option value="168">7 days</option>
              </select>
            </label>
            <button
              className="primary ai-controls"
              disabled={!data || busy || (remote && !data.available)}
              onClick={() =>
                act(url, { label, hours, revision: p.revision, public: remote })
              }
            >
              {busy ? (
                <>
                  <LoaderCircle className="spin" />
                  Working…
                </>
              ) : (
                <>
                  <Link2 />
                  {data?.hosted
                    ? "Create link"
                    : remote
                      ? "Create internet link"
                      : "Create test link"}
                </>
              )}
            </button>
          </>
        )}
        <div className="row links-title">
          <b className="grow">Links &amp; submissions</b>
          <button
            aria-label="Refresh links"
            className="plain"
            disabled={busy}
            onClick={() => reload().catch((e) => setError(e.message))}
          >
            <RefreshCw />
          </button>
        </div>
        {!data?.links.length && <p>No links yet.</p>}
        {data?.links.map((l) => (
          <div key={l.id} className="invitation row wrap">
            <div className="grow">
              <b>
                {l.submitted
                  ? l.submitter || "Name not recorded"
                  : l.label || (l.public ? "Internet link" : "Local test")}
              </b>
              {l.submitted && l.label && (
                <small>Private note · {l.label}</small>
              )}
              <small>
                {l.status} ·{" "}
                {data?.hosted ? "Hosted" : l.public ? "Internet" : "Local"} · r
                {l.rev}
              </small>
              <small>
                {l.submitted ? "Submitted " : "Expires "}
                {new Date((l.submitted || l.expires) * 1000).toLocaleString()}
              </small>
              {!!l.issues && (
                <small className="uncertain">
                  Check PDF layout · {l.issues} alerts
                </small>
              )}
            </div>
            {l.submitted ? (
              <a href={"/api/" + url + "/" + l.id + "/pdf"}>
                <Download />
                {p.word ? "DOCX" : "PDF"}
              </a>
            ) : (
              l.status === "Active" && (
                <button
                  disabled={busy}
                  onClick={() => act(url + "/" + l.id + "/revoke")}
                >
                  Revoke
                </button>
              )
            )}
          </div>
        ))}
        {data?.running && (
          <div className="ai-meter">
            {stop && (
              <p>Revoke all active internet links across all projects?</p>
            )}
            <button
              disabled={busy}
              onClick={() => (stop ? act("sharing/stop") : setStop(true))}
            >
              {stop ? "Revoke all & stop" : "Stop internet sharing"}
            </button>
            {stop && (
              <button className="plain" onClick={() => setStop(false)}>
                Cancel
              </button>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
