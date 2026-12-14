import { useRef, useState, useEffect, type ReactNode } from "react";
import { X, KeyRound, LoaderCircle } from "lucide-react";
import { api } from "./types";

export type Usage = {
  hosted?: boolean;
  configured: boolean;
  tokens: number;
  rate: number;
  probe?: number;
};
export function cost(tokens: number, rate: number) {
  return "$" + ((tokens * rate) / 1e6).toFixed(6);
}
export function Modal({
  title,
  children,
  close,
  wide = false,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog
      className={"project-dialog ai-dialog" + (wide ? " wide" : "")}
      aria-label={title}
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <div className="row ai-head">
        <h2 className="grow">{title}</h2>
        <button className="plain" aria-label={"Close " + title} onClick={close}>
          <X />
        </button>
      </div>
      {children}
    </dialog>
  );
}

export function AISettings({
  close,
  changed,
}: {
  close: () => void;
  changed?: (v: Usage) => void;
}) {
  const [usage, setUsage] = useState<Usage>();
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(true);
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");
  async function run(action: "load" | "key" | "test" | "remove") {
    setBusy(true);
    setMsg("");
    setError("");
    try {
      const u = await api<Usage>(
        action === "load" ? "jev" : action === "test" ? "jev/test" : "jev/key",
        action === "load"
          ? undefined
          : action === "test"
            ? {}
            : { key: action === "remove" ? null : key.trim() },
      );
      setUsage(u);
      changed?.(u);
      setKey("");
      if (action === "test")
        setMsg(
          "Connected to Jev · " +
            u.probe +
            " input tokens · " +
            cost(u.probe!, u.rate),
        );
      if (action === "remove")
        setMsg("Key removed. Local suggestions are available.");
      if (action === "key")
        setMsg("Key saved. Test the connection when ready.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    void run("load");
  }, []);
  return (
    <Modal
      title="AI settings"
      close={() => {
        if (!busy) close();
      }}
    >
      <div className="ai-body">
        <div className="row">
          <span className="doc-icon">
            <KeyRound />
          </span>
          <b className="grow">TypeSafe · Jev</b>
          <em>{usage?.configured ? "Key saved" : "Optional"}</em>
        </div>
        <p>
          Use this key for Smart mapping and field detection. Smart mapping
          shares field details. Visual searches send a previewed page image only
          when you choose to send it.
        </p>
        {usage?.hosted ? (
          <>
            <p>Manage TYPESAFE_API_KEY in the hosting environment.</p>
            <button
              disabled={busy || !usage.configured}
              onClick={() => run("test")}
            >
              Test connection
            </button>
          </>
        ) : (
          <form
            autoComplete="off"
            onSubmit={(e) => {
              e.preventDefault();
              if (key.trim() && !busy) void run("key");
            }}
          >
            <label>
              TypeSafe API key
              <input
                type="password"
                autoComplete="new-password"
                spellCheck={false}
                maxLength={512}
                placeholder={
                  usage?.configured
                    ? "Enter a replacement key"
                    : "Paste your key here"
                }
                value={key}
                onChange={(e) => setKey(e.target.value)}
                disabled={busy}
              />
            </label>
            <small>
              Saved in an unencrypted, owner-only file in Docky’s local data
              folder. Excluded from exports.
            </small>
            <div className="row wrap ai-controls">
              <button className="primary" disabled={busy || !key.trim()}>
                {usage?.configured ? "Replace key" : "Save key"}
              </button>
              <button
                type="button"
                disabled={busy || !!key || !usage?.configured}
                onClick={() => run("test")}
              >
                Test connection
              </button>
              {usage?.configured && (
                <button
                  className="plain"
                  type="button"
                  disabled={busy}
                  onClick={() => run("remove")}
                >
                  Remove key
                </button>
              )}
              {busy && <LoaderCircle className="spin" />}
            </div>
          </form>
        )}
        {msg && (
          <div role="status" className="ai-good">
            {msg}
          </div>
        )}
        {error && (
          <div role="alert" className="ai-error">
            {error}
          </div>
        )}
        <p>
          Testing sends one sample field to Jev and may incur a small charge. No
          project data is used.
        </p>
        {usage && (
          <div className="ai-meter">
            <b>Recorded usage</b>
            <div>
              {usage.tokens.toLocaleString()} input tokens ·{" "}
              {cost(usage.tokens, usage.rate)}
            </div>
            <small>
              Estimated at ${usage.rate} per million input tokens, including
              tests. Check TypeSafe for billing.
            </small>
          </div>
        )}
      </div>
    </Modal>
  );
}
