import { useEffect, useState } from "react";
import {
  ArrowDown,
  Sparkles,
  ArrowUp,
  Check,
  ChevronRight,
  Link2,
  Pencil,
  ScanLine,
  Search,
  SquareCheckBig,
  Type,
  X,
  AlertTriangle,
} from "lucide-react";
import {
  locations,
  type Field,
  type Project,
  type Question,
  type Spec,
} from "./types";

import { Organize } from "./Organize";
import { SmartMapping, FormatSelect, types } from "./SmartMapping";
type Props = {
  p: Project;
  selected: string;
  select: (key: string, f?: Field) => void;
  fields: (key: string) => Field[];
  save: (s: Spec) => void;
  editing: boolean;
  setEditing: (v: boolean) => void;
  editPlacements: () => void;
};

export function Mapper({
  p,
  selected,
  select,
  fields,
  save,
  editing,
  setEditing,
  editPlacements,
}: Props) {
  const spec = p.spec;
  const [organize, setOrganize] = useState(false);
  const [smart, setSmart] = useState(false);
  const [draft, setDraft] = useState(spec);
  const [search, setSearch] = useState("");
  const [focus, setFocus] = useState("");
  useEffect(() => {
    setSearch("");
    requestAnimationFrame(() =>
      document
        .querySelector(".question.selected")
        ?.scrollIntoView({ block: "nearest" }),
    );
  }, [selected]);
  const [reviewOnly, setReviewOnly] = useState(false);
  const pending = spec.questions.filter((q) => q.review);
  const filtered = (
    reviewOnly && pending.length ? pending : spec.questions
  ).filter((q) =>
    [q.prompt, q.group, ...fields(q.id).map((f) => f.name)]
      .join(" ")
      .toLowerCase()
      .includes(search.toLowerCase()),
  );
  const current = spec.questions.find((q) => q.id === selected);
  const idx = spec.questions.findIndex((q) => q.id === selected);
  const unbound = p.fields.filter(
    (f) =>
      !spec.bindings[f.id].question || spec.bindings[f.id].question === "prior",
  );
  function move(n: number) {
    const next = structuredClone(spec);
    next.questions.splice(idx + n, 0, ...next.questions.splice(idx, 1));
    save(next);
  }
  function edit(field?: Field) {
    setDraft(structuredClone(spec));
    setFocus(field?.id ?? "");
    setEditing(true);
    document.querySelector(".panel")?.scrollTo(0, 0);
  }
  if (editing) {
    const q = draft.questions.find((q) => q.id === selected);
    const update = () => setDraft(structuredClone(draft));
    const shown = focus
      ? p.fields.filter((f) => f.id === focus)
      : fields(selected);
    const destinations = Object.values(draft.bindings).map((b) => b.question);
    const valid =
      shown.every(
        (f) =>
          draft.bindings[f.id].question || draft.bindings[f.id].reason?.trim(),
      ) &&
      (!q || (q.group.trim() && q.prompt.trim()));
    return (
      <>
        <div className="row">
          <h2>{focus ? "Field mapping" : "Edit question"}</h2>
          <div className="grow" />
          <button className="plain" onClick={() => setEditing(false)}>
            <X />
          </button>
        </div>
        {q && !focus && (
          <>
            <label>
              Question label
              <input
                value={q.prompt}
                maxLength={200}
                onChange={(e) => {
                  q.prompt = e.target.value;
                  update();
                }}
              />
            </label>
            {q.type === "text" && (
              <label>
                Answer type
                <FormatSelect
                  value={q.format}
                  change={(format) => {
                    q.format = format;
                    update();
                  }}
                />
              </label>
            )}
            {p.flatSource && shown.length > 0 && (
              <small>
                To change the PDF field itself, return to Map fields and choose
                Edit placements.
              </small>
            )}
            <label>
              Group
              <input
                list="groups"
                value={q.group}
                onChange={(e) => {
                  q.group = e.target.value;
                  update();
                }}
              />
            </label>
            <datalist id="groups">
              {[...new Set(spec.questions.map((q) => q.group))].map((g) => (
                <option key={g}>{g}</option>
              ))}
            </datalist>
            <label className="check">
              <input
                type="checkbox"
                checked={q.required}
                onChange={(e) => {
                  q.required = e.target.checked;
                  update();
                }}
              />
              Required
            </label>
            {q.review && (
              <div className="notice">
                Check the role and source labels before saving. Saving confirms
                your review.
              </div>
            )}
            <label>
              Show this question
              <select
                aria-label="Show this question"
                value={q.when}
                onChange={(e) => {
                  q.when = e.target.value;
                  q.match = "";
                  q.operator =
                    spec.questions.find((t) => t.id === q.when)?.type ===
                    "check"
                      ? "checked"
                      : "answered";
                  update();
                }}
              >
                <option value="">Always</option>
                {spec.questions
                  .filter((t) => t.id !== q.id)
                  .map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.type === "check" ? "If checked" : "Based on"} ·{" "}
                      {t.prompt}
                    </option>
                  ))}
              </select>
            </label>
            {q.when && (
              <>
                <label>
                  Condition
                  <select
                    aria-label="Condition"
                    value={q.operator ?? "checked"}
                    onChange={(e) => {
                      q.operator = e.target.value as Question["operator"];
                      q.match = "";
                      update();
                    }}
                  >
                    {spec.questions.find((t) => t.id === q.when)?.type ===
                    "check" ? (
                      <>
                        <option value="checked">Is checked</option>
                        <option value="unchecked">Is unchecked</option>
                      </>
                    ) : (
                      <>
                        <option value="answered">Has an answer</option>
                        <option value="equals">Equals</option>
                        <option value="not_equals">Does not equal</option>
                        <option value="contains">Contains</option>
                      </>
                    )}
                  </select>
                </label>
                {["equals", "not_equals", "contains"].includes(
                  q.operator ?? "",
                ) && (
                  <label>
                    Compare with
                    {q.operator !== "contains" && fields(q.when)[0]?.options ? (
                      <select
                        value={q.match ?? ""}
                        onChange={(e) => {
                          q.match = e.target.value;
                          update();
                        }}
                      >
                        <option value="">Choose an answer</option>
                        {Object.keys(fields(q.when)[0].options!).map((k) => (
                          <option key={k}>{k}</option>
                        ))}
                      </select>
                    ) : (
                      <input
                        maxLength={200}
                        placeholder={
                          spec.questions.find((t) => t.id === q.when)
                            ?.format === "date"
                            ? "YYYY-MM-DD"
                            : "Answer to match"
                        }
                        value={q.match ?? ""}
                        onChange={(e) => {
                          q.match = e.target.value;
                          update();
                        }}
                      />
                    )}
                  </label>
                )}
              </>
            )}
          </>
        )}
        {shown.map((f) => {
          const b = draft.bindings[f.id];
          return (
            <div className="card" key={f.id}>
              <b>
                {Array.from(
                  new Set(locations(f).map((spot) => "p" + spot.page)),
                ).join(", ")}{" "}
                · {f.name}
              </b>
              <p>Source label · {f.label}</p>
              {f.near && <small>Nearby text · {f.near}</small>}
              {f.options ? (
                <small>
                  Printed choice → PDF value ·{" "}
                  {Object.entries(f.options)
                    .map(([k, v]) => k + " → " + v)
                    .join(", ")}
                </small>
              ) : (
                f.exports.length > 0 && (
                  <small>Checked value · {f.exports.join(", ")}</small>
                )
              )}
              <label>
                Use answer from
                <select
                  value={b.question}
                  onChange={(e) => {
                    let id = e.target.value;
                    if (id === "new") {
                      id = "q_" + crypto.randomUUID().replaceAll("-", "");
                      draft.questions.push({
                        id,
                        prompt: f.label,
                        format: "text",
                        type: f.type as Question["type"],
                        required: false,
                        group: current?.group ?? "Other",
                        when: current?.when ?? "",
                        operator: current?.operator,
                        match: current?.match,
                        review: true,
                      });
                    }
                    draft.bindings[f.id] = { question: id };
                    update();
                  }}
                >
                  <option value="">Leave blank</option>
                  {f.type !== "unsupported" && (
                    <option value="new">+ Split into a new question</option>
                  )}
                  {b.question === "prior" && (
                    <option value="prior">Test-only prior name</option>
                  )}
                  {draft.questions
                    .filter(
                      (t) =>
                        t.type === f.type &&
                        (t.type !== "choice" ||
                          JSON.stringify(
                            Object.keys(fields(t.id)[0]?.options ?? {}).sort(),
                          ) ===
                            JSON.stringify(
                              Object.keys(f.options ?? {}).sort(),
                            )),
                    )
                    .map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.prompt}
                      </option>
                    ))}
                </select>
              </label>
              {!b.question && (
                <label>
                  Reason for leaving blank
                  <input
                    maxLength={200}
                    value={b.reason ?? ""}
                    onChange={(e) => {
                      b.reason = e.target.value;
                      update();
                    }}
                  />
                </label>
              )}
            </div>
          );
        })}
        <div className="actions">
          <button onClick={() => setEditing(false)}>Cancel</button>
          <button
            className="primary"
            disabled={!valid}
            onClick={() => {
              if (q && !focus) q.review = false;
              draft.questions = draft.questions.filter(
                (t) =>
                  destinations.includes(t.id) ||
                  draft.questions.some((b) => b.when === t.id),
              );
              save(draft);
            }}
          >
            Save revision
          </button>
        </div>
      </>
    );
  }
  return (
    <>
      {organize && (
        <Organize p={p} save={save} close={() => setOrganize(false)} />
      )}
      {smart && (
        <SmartMapping {...{ p, fields, save }} close={() => setSmart(false)} />
      )}
      <div className="row wrap">
        <h2>Questions</h2>
        <em>{spec.questions.length}</em>
        <div className="grow" />
        {!!spec.questions.length && (
          <button onClick={() => setOrganize(true)}>Organize with Jev</button>
        )}
        {!p.flatSource && (
          <button className="tinted" onClick={() => setSmart(true)}>
            <Sparkles />
            Smart mapping
          </button>
        )}
      </div>
      <p>
        {p.fields.length} PDF field{p.fields.length === 1 ? "" : "s"} ·{" "}
        {p.pages.length} page{p.pages.length === 1 ? "" : "s"} · Select a
        question to see its destinations.
      </p>
      {p.flatSource && (
        <div className="row wrap mapper-tools">
          <button onClick={editPlacements}>
            <ScanLine />
            Edit placements
          </button>
          <button className="tinted" onClick={() => setSmart(true)}>
            <Sparkles />
            Smart mapping
          </button>
        </div>
      )}
      {p.florida && !spec.role && (
        <div className="notice role">
          <b>Is the petitioner completing this form?</b>
          <div>
            Three name fields and two email fields share answers. Confirm this
            role for the sample.
          </div>
          <button onClick={() => save({ ...spec, role: "petitioner" })}>
            Confirm petitioner
          </button>
        </div>
      )}
      {p.florida && spec.role && (
        <div className="roleok">
          <Check />
          Petitioner scenario
          <button className="plain" onClick={() => save({ ...spec, role: "" })}>
            Reset
          </button>
        </div>
      )}
      {pending.length > 0 && (
        <button
          onClick={() => {
            setSearch("");
            setReviewOnly(!reviewOnly);
            if (!reviewOnly) select(pending[0].id);
          }}
        >
          <AlertTriangle />
          {reviewOnly
            ? "Show all questions"
            : "Review flagged questions"} · {pending.length}
        </button>
      )}
      <div className="search">
        <Search />
        <input
          aria-label="Search questions"
          placeholder="Search questions or fields"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>
      {unbound.length > 0 && (
        <details open={!current}>
          <summary>{unbound.length} blank or unresolved</summary>
          {unbound.map((f) => (
            <button className="blankitem" key={f.id} onClick={() => edit(f)}>
              p{f.page} · {f.name}
              <small>{spec.bindings[f.id].reason || "Needs a decision"}</small>
            </button>
          ))}
        </details>
      )}
      {filtered.map((q, i) => {
        const linked = fields(q.id).flatMap(locations);
        return (
          <div key={q.id}>
            {q.group !== filtered[i - 1]?.group && <h4>{q.group}</h4>}
            <div
              className={"question " + (q.id === selected ? "selected" : "")}
            >
              <button className="qtitle" onClick={() => select(q.id)}>
                {q.type !== "text" ? <SquareCheckBig /> : <Type />}
                <span className="grow">
                  {q.prompt}
                  {q.required ? " *" : ""}
                </span>
                {q.format !== "text" && <small>{q.format}</small>}
                {q.review && <AlertTriangle color="#b66412" />}
                {q.when && <small>Conditional</small>}
                {linked.length > 0 && (
                  <em>
                    <Link2 />
                    {linked.length}
                  </em>
                )}
                <ChevronRight />
              </button>
              {q.id === selected && (
                <div className="expanded">
                  {p.flatSource && linked.length > 0 && (
                    <div className="row field-kind">
                      <small className="grow">
                        {linked[0].rows
                          ? "Multiline text"
                          : types[q.type === "text" ? q.format : q.type]}
                      </small>
                      <button className="plain" onClick={editPlacements}>
                        Change field type
                      </button>
                    </div>
                  )}
                  {linked.map((f) => (
                    <button
                      className="dest"
                      key={f.locationId}
                      onClick={() => select(q.id, f)}
                      title={f.label}
                    >
                      <span>p{f.page}</span>
                      {f.name}
                      {f.option ? " · " + f.option : ""}
                    </button>
                  ))}
                  {q.when && (
                    <p>
                      Shown when{" "}
                      {spec.questions.find((t) => t.id === q.when)?.prompt} ·{" "}
                      {(q.operator ?? "checked").replace("_", " ")} {q.match}
                    </p>
                  )}
                  {!linked.length && <p>Controls follow-up questions.</p>}
                  <div className="row">
                    {q.review && (
                      <button
                        className="primary"
                        onClick={() => {
                          const next = structuredClone(spec);
                          next.questions[idx].review = false;
                          const other = pending.find(
                            (item) => item.id !== q.id,
                          );
                          if (other) select(other.id);
                          else setReviewOnly(false);
                          save(next);
                        }}
                      >
                        Confirm
                      </button>
                    )}
                    <button onClick={() => edit()}>
                      <Pencil />
                      Edit mapping
                    </button>
                    <div className="grow" />
                    <button
                      aria-label="Move up"
                      disabled={!idx}
                      onClick={() => move(-1)}
                    >
                      <ArrowUp />
                    </button>
                    <button
                      aria-label="Move down"
                      disabled={idx === spec.questions.length - 1}
                      onClick={() => move(1)}
                    >
                      <ArrowDown />
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        );
      })}
      {!filtered.length && <p>No matching questions.</p>}
    </>
  );
}
