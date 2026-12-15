"use strict";
const el = (id) => document.getElementById(id);
const token = location.hash.slice(1);
const fields = new Map();
let info,
  answers,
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
  answers = null;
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
function current() {
  const answers = {};
  for (const [key, input] of fields)
    if (!input.disabled)
      answers[key] = input.type === "checkbox" ? input.checked : input.value;
  return answers;
}
function update() {
  el("saved").textContent = "";
  const values = current();
  const map = new Map(info.questions.map((q) => [q.id, q]));
  const shown = new Map();
  function visible(q) {
    if (shown.has(q.id)) return shown.get(q.id);
    const v = values[q.when],
      t = String(v || "")
        .trim()
        .toLowerCase(),
      m = q.match.trim().toLowerCase();
    const show =
      !q.when ||
      (visible(map.get(q.when)) &&
        {
          checked: v === true,
          unchecked: v !== true,
          answered: !!t,
          equals: t === m,
          not_equals: !!t && t !== m,
          contains: t.includes(m),
        }[q.operator]);
    shown.set(q.id, show);
    return show;
  }
  for (const q of info.questions) {
    const input = fields.get(q.id);
    const show = visible(q);
    input.disabled = !show;
    input.parentElement.hidden = !show;
    if (!show) {
      if (q.type === "check") input.checked = false;
      else input.value = "";
    }
  }
  for (const section of el("fields").children)
    section.hidden = !section.querySelector("label:not([hidden])");
}
async function openForm() {
  try {
    info = await call("open");
    el("title").textContent = info.title;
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
      if (info.draft && q.id in info.draft) {
        if (q.type === "check") input.checked = info.draft[q.id];
        else input.value = info.draft[q.id];
      }
      input.addEventListener("input", update);
      fields.set(q.id, input);
      label.append(input);
      section.append(label);
    }
    for (let i = 1; i <= info.pages; i++)
      el("pages").add(new Option("Page " + i + " of " + info.pages, i));
    update();
    el("questions").hidden = false;
  } catch (e) {
    if (!generation) end("Link unavailable", e.message);
  }
}
el("save").onclick = async () => {
  const snapshot = current();
  el("save").disabled = true;
  error();
  try {
    const saved = await call("save", {
      answers: snapshot,
      draft_rev: info.draft_rev,
    });
    info.draft_rev = saved.draft_rev;
    el("saved").textContent =
      JSON.stringify(current()) === JSON.stringify(snapshot)
        ? "Saved. Reopen this link to resume."
        : "Saved earlier answers. Save again for recent changes.";
  } catch (e) {
    error(e.message);
  } finally {
    if (el("save")) el("save").disabled = false;
  }
};
async function preview() {
  const id = ++generation;
  error();
  el("send").disabled = true;
  el("preview").hidden = true;
  el("status").textContent = "Preparing your preview…";
  try {
    const result = await call("preview", {
      answers,
      draft_rev: info.draft_rev,
      page: Number(el("pages").value),
    });
    if (id !== generation) return;
    el("preview").src = "data:image/png;base64," + result.png;
    el("preview").hidden = false;
    el("status").textContent = result.overflow
      ? "Some answers may be too long. Check the layout before submitting."
      : "";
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
  if (el("save").disabled) return;
  answers = {};
  el("summary").replaceChildren(text("h2", "Your answers"));
  for (const q of info.questions) {
    const input = fields.get(q.id);
    if (input.disabled) continue;
    const v = q.type === "check" ? input.checked : input.value;
    answers[q.id] = v;
    const row = document.createElement("div");
    row.append(
      text("small", q.prompt),
      text(
        "strong",
        typeof v === "boolean" ? (v ? "Checked" : "Unchecked") : v || "—",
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
  error();
  el("questions").hidden = false;
  el("review").hidden = true;
  el("step").textContent = "01   /   ANSWER";
  el("intro").textContent = "Check your answers. Required fields are marked *.";
  window.scrollTo(0, 0);
};
el("submit-form").onsubmit = async (event) => {
  event.preventDefault();
  if (el("send").disabled) return;
  const submitter = el("submitter").value.trim();
  error();
  for (const k of ["send", "edit", "pages", "submitter"]) el(k).disabled = true;
  el("send").textContent = "Submitting…";
  try {
    const copy = await call("submit", {
      answers,
      submitter,
      draft_rev: info.draft_rev,
    });
    end("Form submitted", "Your completed PDF was sent to the form creator.");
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
