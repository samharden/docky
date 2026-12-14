import { useEffect, useState, type ReactNode, type FormEvent } from "react";
import { ArrowRight, LogOut, LockKeyhole } from "lucide-react";

type Status = { signedIn: boolean; setup: boolean };
async function auth(action: string, body?: object): Promise<Status> {
  const response = await fetch("/api/auth/" + action, {
    cache: "no-store",
    ...(body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Docky": "local" },
          body: JSON.stringify(body),
        }
      : {}),
  });
  if (response.status === 204) return { signedIn: false, setup: false };
  const data = await response.json().catch(() => ({}));
  if (!response.ok || typeof data.signedIn !== "boolean")
    throw Error(data.detail || "Could not contact the studio. Try again.");
  return data;
}

export function SignOut() {
  return (
    <button
      aria-label="Sign out"
      className="plain sign-out"
      title="Sign out"
      onClick={() => window.dispatchEvent(new Event("docky:logout"))}
    >
      <LogOut />
      <span>Sign out</span>
    </button>
  );
}

export function OwnerGate({ children }: { children: ReactNode }) {
  const [status, set] = useState<Status>();
  const [error, fail] = useState("");
  const [pending, busy] = useState(false);
  const [retryLogout, retry] = useState(false);
  const setup = status?.setup;
  async function check() {
    fail("");
    try {
      set(await auth("status"));
    } catch (e) {
      fail((e as Error).message);
    }
  }
  async function logout() {
    set({ signedIn: false, setup: false });
    history.replaceState(null, "", location.pathname);
    busy(true);
    try {
      await auth("logout", {});
      retry(false);
      fail("");
      if ("BroadcastChannel" in window) {
        const channel = new BroadcastChannel("docky-owner");
        channel.postMessage("logout");
        channel.close();
      }
    } catch {
      retry(true);
      fail("Could not confirm sign-out. Reconnect and try again.");
    } finally {
      busy(false);
    }
  }
  useEffect(() => {
    void check();
  }, []);
  useEffect(() => {
    if (!status?.signedIn) return;
    let active = false,
      stopped = false,
      checking = false,
      lastCheck = Date.now();
    const channel =
      "BroadcastChannel" in window ? new BroadcastChannel("docky-owner") : null;
    function lock() {
      if (stopped) return;
      stopped = true;
      set({ signedIn: false, setup: false });
      fail("Your session ended. Sign in to continue.");
    }
    if (channel) channel.onmessage = lock;
    function interact() {
      if (document.visibilityState === "visible") active = true;
    }
    async function verify() {
      if (stopped || checking) return;
      checking = true;
      const touch = active && document.visibilityState === "visible";
      active = false;
      try {
        const result = touch ? await auth("touch", {}) : await auth("status");
        if (!result.signedIn) lock();
        else lastCheck = Date.now();
      } catch {
        lock();
      } finally {
        checking = false;
      }
    }
    function resume() {
      if (Date.now() - lastCheck > 30000) void verify();
    }
    function fromCache(event: PageTransitionEvent) {
      if (event.persisted) window.location.reload();
    }
    const interval = window.setInterval(verify, 30000);
    const events = ["pointerdown", "keydown", "wheel", "touchstart"];
    for (const event of events)
      window.addEventListener(event, interact, { passive: true });
    window.addEventListener("pageshow", fromCache);
    window.addEventListener("focus", resume);
    window.addEventListener("docky:expired", lock);
    window.addEventListener("docky:logout", logout);
    return () => {
      stopped = true;
      channel?.close();
      window.clearInterval(interval);
      for (const event of events) window.removeEventListener(event, interact);
      window.removeEventListener("pageshow", fromCache);
      window.removeEventListener("focus", resume);
      window.removeEventListener("docky:expired", lock);
      window.removeEventListener("docky:logout", logout);
    };
  }, [status?.signedIn]);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const password = String(data.get("password"));
    if (setup && password !== data.get("confirmation")) {
      fail("The passwords don’t match.");
      return;
    }
    busy(true);
    fail("");
    try {
      set(
        await auth("login", {
          username: data.get("username"),
          password,
          code: data.get("code") || "",
        }),
      );
    } catch (e) {
      fail((e as Error).message);
    } finally {
      busy(false);
    }
  }
  if (status?.signedIn) return <>{children}</>;
  return (
    <main className="owner-gate">
      <section>
        <div className="owner-logo">
          <img width="36" height="36" src="/mark.svg" alt="" />
          Docky
        </div>
        <h1>{setup ? "Set up your login" : "Sign in"}</h1>
        {error && (
          <p className="ai-error" role="alert">
            {error}
          </p>
        )}
        {retryLogout ? (
          <button disabled={pending} onClick={logout}>
            Retry sign-out
          </button>
        ) : !status ? (
          error ? (
            <button onClick={check}>Try again</button>
          ) : (
            <p role="status">Checking your workspace…</p>
          )
        ) : (
          <>
            <p>
              {setup
                ? "Create the owner account for this local library. Your existing projects will stay in place."
                : "Access your projects, interviews and submissions."}
            </p>
            <form onSubmit={submit}>
              {setup && (
                <label>
                  One-time setup code
                  <input
                    name="code"
                    required
                    autoComplete="off"
                    spellCheck={false}
                    autoCapitalize="none"
                  />
                  <small>
                    Open <code>.local/owner-setup.code</code> in your Docky
                    folder. Copy the code here once. If you set DOCKY_HOME, look
                    there instead.
                  </small>
                </label>
              )}
              <label>
                Username
                <input
                  name="username"
                  autoComplete="username"
                  autoCapitalize="none"
                  spellCheck={false}
                  required
                  maxLength={100}
                />
              </label>
              <label>
                Password
                <input
                  type="password"
                  name="password"
                  autoComplete={setup ? "new-password" : "current-password"}
                  minLength={setup ? 15 : 1}
                  maxLength={setup ? 256 : 512}
                  required
                />
                {setup && (
                  <small>
                    Use at least 15 characters. A password manager can generate
                    and save a unique passphrase.
                  </small>
                )}
              </label>
              {setup && (
                <label>
                  Confirm password
                  <input
                    type="password"
                    name="confirmation"
                    autoComplete="new-password"
                    required
                  />
                </label>
              )}
              <button className="primary" disabled={pending}>
                {pending
                  ? "Please wait…"
                  : setup
                    ? "Create account"
                    : "Sign in"}
                <ArrowRight />
              </button>
            </form>
            <small className="owner-hint">
              <LockKeyhole />{" "}
              {setup
                ? "Keep your setup code and password private."
                : "Have an invitation? Open the full link sent to you."}
            </small>
          </>
        )}
      </section>
    </main>
  );
}
