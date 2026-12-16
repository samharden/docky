import { compile, edit, initialize } from "./rules.mjs";

const el = (id) => document.getElementById(id);
const token = location.hash.slice(1);
const fields = new Map();
let info,
  plan,
  state,
  reviewSnapshot,
  generation = 0;

function text(tag, value) {
  const node = document.createElement(tag);
  node.textContent = value;
  return node;
}

function error(message = "") {
  el("error").textContent = message;
  el("error").hidden = !message;
  if (message) el("error").scrollIntoView({ block: "center" });
}

function end(title, message) {
  generation++;
  el("step").textContent = "DOCKY";
  el("title").textContent = title;
  el("intro").textContent = message;
  for (const k of ["questions", "review", "expiry"]) {
    el(k).hidden = true;
    el(k).replaceChildren();
  }
  fields.clear();
  plan = null;
  state = null;
  reviewSnapshot = null;
  error();
  history.replaceState(null, "", location.pathname);
  window.scrollTo(0, 0);
}

async function call(action, body = {}) {
  if (!/^[A-Za-z0-9_-]{43}$/.test(token))
    throw Error("Open the full link supplied by the sender.");
  const response = await fetch("./" + action, {
    method: "POST",
    redirect: "error",
    headers: {
      "Content-Type": "application/json",
      "X-Docky": "local",
      "X-Invitation": token,
    },
    body: JSON.stringify(body),
  });
  if (response.ok && action === "submit") return response.blob();
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 410) end("Link unavailable", result.detail);
    throw Error(
      result.detail || "Unable to connect. Try again or contact the sender.",
    );
  }
  return result;
}

function syncDom() {
  if (!info || !state) return;
  const visibleSet = new Set(state.visible);
  for (const q of info.questions) {
    const input = fields.get(q.id);
    if (!input) continue;
    const show = visibleSet.has(q.id);
    input.disabled = !show;
    input.parentElement.hidden = !show;
    if (!show) {
      if (q.type === "check") {
        if (input.checked) input.checked = false;
      } else if (input.value !== "") {
        input.value = "";
      }
    } else {
      const val = state.answers[q.id];
      if (q.type === "check") {
        const want = val === true;
        if (input.checked !== want) input.checked = want;
      } else {
        const want = typeof val === "string" ? val : "";
        if (input.value !== want) input.value = want;
      }
    }
  }
  for (const section of el("fields").children) {
    section.hidden = !section.querySelector("label:not([hidden])");
  }
}

async function openForm() {
  try {
    info = await call("open");
    plan = compile(info.questions);
    state = info.draft
      ? initialize(plan, { mode: "resume", answers: info.draft })
      : initialize(plan, { mode: "new" });
    reviewSnapshot = null;

    el("title").textContent = info.title;
    if (info.word) {
      el("pages").hidden = true;
      el("download").download = "completed-form.docx";
      el("download").textContent = "Download my Word document";
    }
    el("intro").textContent =
      "Complete the questions below. Required fields are marked *. This pilot is for fictional information only.";
    el("expiry").textContent =
      "Link expires " +
      new Date(info.expires * 1000).toLocaleString() +
      (info.draft ? ". Saved answers restored." : ".");
    el("step").textContent = "01   /   ANSWER";
    if (info.feedback) {
      el("feedback").hidden = false;
      el("feedback").textContent = "Requested changes — " + info.feedback;
    }

    let section, group;
    for (const q of info.questions) {
      if (!section || group !== q.group) {
        group = q.group;
        section = document.createElement("section");
        section.append(text("h2", q.group));
        el("fields").append(section);
      }
      const label = text("label", q.prompt + (q.required ? " *" : ""));
      const hasOptions = Array.isArray(q.options) && q.options.length > 0;
      const input = document.createElement(
        q.type === "choice" || hasOptions
          ? "select"
          : q.multiline
            ? "textarea"
            : "input",
      );
      if (q.type === "choice" || hasOptions) {
        input.add(new Option("Select an option", ""));
        for (const value of q.options) input.add(new Option(value, value));
      } else if (q.type === "check") {
        input.type = "checkbox";
        label.className = "check";
      } else if (q.multiline) {
        input.rows = 5;
        input.maxLength = 1500;
      } else {
        input.type =
          { phone: "tel", date: "date", email: "email" }[q.format] || "text";
        if (["number", "currency"].includes(q.format))
          input.inputMode = "decimal";
        input.maxLength = 1500;
      }
      input.required = q.required;
      const onEdit = () => {
        if (!plan || !state) return;
        const rawValue = q.type === "check" ? input.checked : input.value;
        state = edit(plan, state, q.id, rawValue);
        reviewSnapshot = null;
        el("saved").textContent = "";
        syncDom();
      };
      input.addEventListener("input", onEdit);
      input.addEventListener("change", onEdit);
      fields.set(q.id, input);
      label.append(input);
      section.append(label);
    }
    for (let i = 1; i <= info.pages; i++)
      el("pages").add(new Option("Page " + i + " of " + info.pages, i));
    syncDom();
    el("questions").hidden = false;
  } catch (e) {
    if (!generation) end("Link unavailable", e.message);
  }
}

el("save").onclick = async () => {
  if (!state) return;
  const snapshot = { ...state.answers };
  el("save").disabled = true;
  error();
  try {
    const saved = await call("save", {
      answers: snapshot,
      draft_rev: info.draft_rev,
    });
    info.draft_rev = saved.draft_rev;
    el("saved").textContent =
      JSON.stringify(state.answers) === JSON.stringify(snapshot)
        ? "Saved. Reopen this link to resume."
        : "Saved earlier answers. Save again for recent changes.";
  } catch (e) {
    error(e.message);
  } finally {
    if (el("save")) el("save").disabled = false;
  }
};

async function preview() {
  if (!reviewSnapshot) return;
  const id = ++generation;
  error();
  el("send").disabled = true;
  el("preview").hidden = true;
  el("word-preview").hidden = true;
  el("status").textContent = "Preparing your preview…";
  try {
    const result = await call("preview", {
      answers: reviewSnapshot.answers,
      draft_rev: info.draft_rev,
      page: Number(el("pages").value),
    });
    if (id !== generation) return;
    if (info.word) {
      el("word-preview").textContent = result.text;
      el("word-preview").hidden = false;
      el("status").textContent =
        "Word text preview · Check the final layout in your download.";
    } else {
      el("preview").src = "data:image/png;base64," + result.png;
      el("preview").hidden = false;
      el("status").textContent = result.overflow
        ? "Some answers may be too long. Check the layout before submitting."
        : "";
    }
    el("send").disabled = false;
  } catch (e) {
    if (id === generation) {
      el("status").textContent = "";
      error(e.message);
    }
  }
}

el("pages").onchange = preview;

el("questions").onsubmit = (e) => {
  e.preventDefault();
  if (el("save").disabled || !state || !plan) return;
  if (state.missing.length > 0) {
    const firstId = state.missing[0];
    const q = plan.byId.get(firstId);
    error(`Required — ${q?.prompt ?? "Complete all required fields."}`);
    fields.get(firstId)?.focus();
    return;
  }
  error();
  reviewSnapshot = state;
  el("summary").replaceChildren(text("h2", "Your answers"));
  for (const id of reviewSnapshot.visible) {
    const q = plan.byId.get(id);
    const display = reviewSnapshot.review[id];
    const row = document.createElement("div");
    row.append(
      text("small", q.prompt),
      text(
        "strong",
        typeof display === "boolean"
          ? display
            ? "Checked"
            : "Unchecked"
          : display || "—",
      ),
    );
    el("summary").append(row);
  }
  el("questions").hidden = true;
  el("review").hidden = false;
  el("step").textContent = "02   /   REVIEW";
  el("intro").textContent = "Review your answers and the completed pages.";
  window.scrollTo(0, 0);
  preview();
};

el("edit").onclick = () => {
  generation++;
  reviewSnapshot = null;
  error();
  el("questions").hidden = false;
  el("review").hidden = true;
  el("step").textContent = "01   /   ANSWER";
  el("intro").textContent = "Check your answers. Required fields are marked *.";
  window.scrollTo(0, 0);
};

el("submit-form").onsubmit = async (event) => {
  event.preventDefault();
  if (el("send").disabled || !reviewSnapshot) return;
  const submitter = el("submitter").value.trim();
  error();
  for (const k of ["send", "edit", "pages", "submitter"]) el(k).disabled = true;
  el("send").textContent = "Submitting…";
  try {
    const copy = await call("submit", {
      answers: reviewSnapshot.answers,
      submitter,
      draft_rev: info.draft_rev,
    });
    end(
      "Form submitted",
      info.word
        ? "Your completed Word document was sent to the form creator."
        : "Your completed PDF was sent to the form creator.",
    );
    el("download").href = URL.createObjectURL(copy);
    el("receipt").hidden = false;
    el("download").focus({ preventScroll: true });
  } catch (e) {
    if (!el("send")) return;
    error(e.message);
    for (const k of ["send", "edit", "pages", "submitter"])
      el(k).disabled = false;
    el("send").textContent = "Submit form";
  }
};

window.addEventListener("hashchange", () => location.reload());
openForm();
