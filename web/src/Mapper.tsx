import { useEffect, useState } from "react";
import {
  ArrowDown,
  Sparkles,
  ArrowUp,
  Check,
  ChevronRight,
  Link2,
  ListChecks,
  Pencil,
  Plus,
  ScanLine,
  Search,
  SquareCheckBig,
  Trash2,
  Type,
  X,
  AlertTriangle,
} from "lucide-react";
import {
  findDateIssues,
  locations,
  normalizeLegacyDates,
  parseDateKey,
  toUSDate,
  validateRules,
  visibilityOperatorsFor,
  type DateIssue,
  type Field,
  type Project,
  type Question,
  type Spec,
} from "./types";

import { Modal } from "./AISettings";
import {
  DefaultRulesEditor,
  DefaultValueInput,
  TextTransformSelect,
  defaultBadge,
  defaultRulesValid,
  defaultSummary,
  describeDefaultRule,
  transformLabel,
} from "./DefaultValueInput";
import { Organize, useOrganizer } from "./Organize";
import {
  parseCustomOptions,
  presetLabel,
  questionOptions,
  usePresets,
  validateCustomOptions,
  type PresetCatalog,
} from "./presets";
import { SmartMapping, FormatSelect, types } from "./SmartMapping";

export function PresetSelect({
  ariaLabel,
  value,
  allowFreeText,
  jurisdiction,
  catalog,
  disabled,
  onChange,
}: {
  ariaLabel: string;
  value: string;
  allowFreeText: boolean;
  jurisdiction?: string;
  catalog?: PresetCatalog;
  disabled?: boolean;
  onChange: (next: string) => void;
}) {
  const presets = catalog?.presets ?? [];
  const suggested = jurisdiction
    ? presets.filter(
        (item) =>
          item.state === jurisdiction ||
          (jurisdiction === "FL" && item.id === "fl_circuits"),
      )
    : [];
  const groups = ["General", "Court", "Counties by state"];
  return (
    <select
      aria-label={ariaLabel}
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value)}
    >
      {allowFreeText && <option value="">Free text (no preset list)</option>}
      <option value="__custom__">Custom multiple-choice options</option>
      {suggested.length > 0 && (
        <optgroup label={`Suggested (${jurisdiction})`}>
          {suggested.map((item) => (
            <option key={"sug-" + item.id} value={item.id}>
              {item.label} ({item.count})
            </option>
          ))}
        </optgroup>
      )}
      {groups.map((group) => {
        const items = presets.filter((item) => item.group === group);
        if (!items.length) return null;
        return (
          <optgroup key={group} label={group}>
            {items.map((item) => (
              <option key={item.id} value={item.id}>
                {item.label} ({item.count})
              </option>
            ))}
          </optgroup>
        );
      })}
    </select>
  );
}

function AddChoiceModal({
  p,
  defaultGroup,
  catalog,
  save,
  select,
  close,
}: {
  p: Project;
  defaultGroup: string;
  catalog?: PresetCatalog;
  save: (s: Spec) => void;
  select: (key: string) => void;
  close: () => void;
}) {
  const [prompt, setPrompt] = useState("");
  const [group, setGroup] = useState(defaultGroup);
  const [source, setSource] = useState("__custom__");
  const [rawOptions, setRawOptions] = useState("");
  const [defaultValue, setDefaultValue] = useState("");
  const [required, setRequired] = useState(false);

  const parsed = parseCustomOptions(rawOptions);
  const optionError =
    source === "__custom__" ? validateCustomOptions(parsed) : "";
  const presetItems =
    source && source !== "__custom__" ? (catalog?.options[source] ?? []) : [];
  const availableOptions = source === "__custom__" ? parsed : presetItems;
  const effectiveDefault = availableOptions.includes(defaultValue)
    ? defaultValue
    : "";
  const valid =
    prompt.trim().length > 0 &&
    group.trim().length > 0 &&
    (source === "__custom__" ? !optionError : presetItems.length > 0);

  return (
    <Modal title="Add multiple-choice question" close={close}>
      <form
        className="ai-body choice-modal"
        onSubmit={(e) => {
          e.preventDefault();
          if (!valid) return;
          const next = structuredClone(p.spec);
          const id = "q_" + crypto.randomUUID().replaceAll("-", "");
          next.questions.push({
            id,
            prompt: prompt.trim(),
            group: group.trim(),
            type: "choice",
            format: "text",
            preset: source === "__custom__" ? "" : source,
            options: source === "__custom__" ? parsed : [],
            default: effectiveDefault,
            default_today: false,
            required,
            when: "",
            review: false,
          });
          close();
          save(next);
          select(id);
        }}
      >
        <p>
          Create a custom dropdown question for intake or conditional branching
          (for example, delivery method, filing role, or a state county list).
        </p>
        <label>
          Question label
          <input
            aria-label="Question label"
            maxLength={200}
            placeholder="e.g., How will you serve this document?"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            required
          />
        </label>
        <label>
          Group
          <input
            aria-label="Group"
            list="choice-groups"
            maxLength={80}
            value={group}
            onChange={(e) => setGroup(e.target.value)}
            required
          />
        </label>
        <datalist id="choice-groups">
          {[...new Set(p.spec.questions.map((q) => q.group))].map((g) => (
            <option key={g}>{g}</option>
          ))}
        </datalist>
        <label>
          Options source
          <PresetSelect
            ariaLabel="Options source"
            value={source}
            allowFreeText={false}
            jurisdiction={p.jurisdiction}
            catalog={catalog}
            onChange={(next) => setSource(next)}
          />
        </label>
        {source === "__custom__" ? (
          <label>
            Options (one per line)
            <textarea
              aria-label="Options (one per line)"
              rows={5}
              placeholder={"Mail\nE-mail\nHand delivery"}
              value={rawOptions}
              onChange={(e) => setRawOptions(e.target.value)}
            />
            <small className={optionError && rawOptions.trim() ? "choice-err" : ""}>
              {optionError && rawOptions.trim()
                ? optionError
                : parsed.length
                  ? `${parsed.length} options`
                  : "Enter at least two options, one per line."}
            </small>
          </label>
        ) : (
          <div className="choice-preview">
            <small>
              {presetItems.length} built-in options:{" "}
              {presetItems.slice(0, 6).join(", ")}
              {presetItems.length > 6 ? "…" : ""}
            </small>
            <button
              type="button"
              className="plain org-preview-link"
              onClick={() => {
                setRawOptions(presetItems.join("\n"));
                setSource("__custom__");
              }}
            >
              Customize list
            </button>
          </div>
        )}
        {availableOptions.length > 0 && (
          <DefaultValueInput
            type="choice"
            format="text"
            options={availableOptions}
            value={effectiveDefault}
            defaultToday={false}
            onChange={({ default: d }) =>
              setDefaultValue(typeof d === "string" ? d : "")
            }
          />
        )}
        <label className="check">
          <input
            type="checkbox"
            checked={required}
            onChange={(e) => setRequired(e.target.checked)}
          />
          Required
        </label>
        <div className="ai-foot row wrap">
          <div className="grow" />
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={!valid}>
            <Plus size={16} />
            Add question
          </button>
        </div>
      </form>
    </Modal>
  );
}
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
  const presets = usePresets();
  const organizer = useOrganizer(p);
  const [smart, setSmart] = useState(false);
  const [addingChoice, setAddingChoice] = useState(false);
  const [pendingDraft, setPendingDraft] = useState<Spec | null>(null);
  const [draft, setDraft] = useState(spec);
  const [customMode, setCustomMode] = useState(false);
  const [customText, setCustomText] = useState("");
  const [search, setSearch] = useState("");
  const [focus, setFocus] = useState("");
  useEffect(() => {
    setPendingDraft(null);
  }, [p.id, p.revision]);
  useEffect(() => {
    setSearch("");
    requestAnimationFrame(() =>
      document
        .querySelector(".question.selected")
        ?.scrollIntoView({ block: "nearest" }),
    );
  }, [selected]);
  useEffect(() => {
    if (!editing || focus) return;
    const targetQ = draft.questions.find((item) => item.id === selected);
    const isCustom = !!targetQ?.options?.length;
    setCustomMode(isCustom);
    setCustomText(isCustom ? (targetQ?.options ?? []).join("\n") : "");
    // Only resync custom-options editor when switching selected question while editing
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing, selected, focus]);
  const [reviewOnly, setReviewOnly] = useState(false);
  const workingSpec = pendingDraft ?? spec;
  const storedDateIssues = findDateIssues(spec.questions);
  const storedNormalizableCount = storedDateIssues.filter(
    (issue) => issue.normalized !== null,
  ).length;
  const countModifiedQuestions = (candidate: Spec) => {
    const origById = new Map(spec.questions.map((item) => [item.id, item]));
    let modified = 0;
    for (const item of candidate.questions) {
      const orig = origById.get(item.id);
      if (!orig || JSON.stringify(orig) !== JSON.stringify(item)) {
        modified += 1;
      }
    }
    return modified;
  };
  const distinctIssueQuestions = (issues: DateIssue[]) => {
    const seen = new Map<string, { id: string; prompt: string; count: number; hasImpossible: boolean }>();
    for (const issue of issues) {
      const existing = seen.get(issue.questionId);
      if (existing) {
        existing.count += 1;
        if (issue.normalized === null) existing.hasImpossible = true;
      } else {
        seen.set(issue.questionId, {
          id: issue.questionId,
          prompt: issue.questionPrompt,
          count: 1,
          hasImpossible: issue.normalized === null,
        });
      }
    }
    return Array.from(seen.values());
  };
  const pending = workingSpec.questions.filter((q) => q.review);
  const filtered = (
    reviewOnly && pending.length ? pending : workingSpec.questions
  ).filter((q) =>
    [q.prompt, q.group, ...fields(q.id).map((f) => f.name)]
      .join(" ")
      .toLowerCase()
      .includes(search.toLowerCase()),
  );
  const current = workingSpec.questions.find((q) => q.id === selected);
  const idx = workingSpec.questions.findIndex((q) => q.id === selected);
  const unbound = p.fields.filter(
    (f) =>
      !workingSpec.bindings[f.id].question ||
      workingSpec.bindings[f.id].question === "prior",
  );
  function move(n: number) {
    const next = structuredClone(workingSpec);
    next.questions.splice(idx + n, 0, ...next.questions.splice(idx, 1));
    save(next);
  }
  function flushCustomInto(candidate: Spec, qId: string) {
    if (focus || !customMode) return;
    const target = candidate.questions.find((item) => item.id === qId);
    if (!target) return;
    target.preset = "";
    target.options = parseCustomOptions(customText);
    if (
      typeof target.default === "string" &&
      target.default &&
      !target.options.includes(target.default)
    ) {
      target.default = "";
    }
    if (target.default_rules?.length) {
      target.default_rules = target.default_rules.map((r) =>
        typeof r.value === "string" &&
        r.value &&
        !target.options!.includes(r.value)
          ? { ...r, value: "" }
          : r,
      );
    }
  }
  function openQuestionForEdit(qId: string, field?: Field, base?: Spec) {
    const cloned = structuredClone(base ?? workingSpec);
    const targetQ = cloned.questions.find((q) => q.id === qId);
    setDraft(cloned);
    setFocus(field?.id ?? "");
    const isCustom = !field && !!targetQ?.options?.length;
    setCustomMode(isCustom);
    setCustomText(isCustom ? (targetQ?.options ?? []).join("\n") : "");
    if (qId !== selected || field) {
      select(qId, field);
    }
    setEditing(true);
    document.querySelector(".panel")?.scrollTo(0, 0);
  }
  function edit(field?: Field) {
    openQuestionForEdit(selected, field);
  }
  function switchEditingQuestion(targetId: string) {
    const next = structuredClone(draft);
    flushCustomInto(next, selected);
    setDraft(next);
    setPendingDraft(JSON.stringify(next) === JSON.stringify(spec) ? null : next);
    setFocus("");
    const targetQ = next.questions.find((item) => item.id === targetId);
    const isCustom = !!targetQ?.options?.length;
    setCustomMode(isCustom);
    setCustomText(isCustom ? (targetQ?.options ?? []).join("\n") : "");
    select(targetId);
    document.querySelector(".panel")?.scrollTo(0, 0);
  }
  function keepEditsAndShowList() {
    const next = structuredClone(draft);
    flushCustomInto(next, selected);
    setPendingDraft(JSON.stringify(next) === JSON.stringify(spec) ? null : next);
    setEditing(false);
    document.querySelector(".panel")?.scrollTo(0, 0);
  }
  function cancelRepairs() {
    setPendingDraft(null);
    setDraft(spec);
    setEditing(false);
  }
  function normalizeAllLegacy(source: Spec, inEdit: boolean) {
    const { questions: nextQuestions, count } = normalizeLegacyDates(
      source.questions,
    );
    if (count === 0) return;
    const nextSpec: Spec = {
      ...structuredClone(source),
      questions: nextQuestions,
    };
    setPendingDraft(nextSpec);
    if (inEdit) {
      setDraft(nextSpec);
    }
  }
  function commitSpec(candidate: Spec) {
    const next = structuredClone(candidate);
    const dests = Object.values(next.bindings).map((b) => b.question);
    next.questions = next.questions.filter(
      (t) =>
        dests.includes(t.id) ||
        next.questions.some(
          (b) =>
            b.when === t.id ||
            (b.default_rules ?? []).some((r) => r.when === t.id),
        ) ||
        (t.type === "choice" && (!!t.preset || (t.options?.length ?? 0) >= 2)),
    );
    save(next);
  }
  if (editing) {
    const q = draft.questions.find((q) => q.id === selected);
    const update = () => {
      const next = structuredClone(draft);
      setDraft(next);
      if (pendingDraft !== null || storedDateIssues.length > 0) {
        setPendingDraft(
          JSON.stringify(next) === JSON.stringify(spec) ? null : next,
        );
      }
    };
    const shown = focus
      ? p.fields.filter((f) => f.id === focus)
      : fields(selected);
    const isMultiline = shown.length > 0 && shown.every((f) => f.rows?.length);
    const standaloneChoice = !!q && !focus && q.type === "choice" && !shown.length;
    const canConfigureChoices =
      !!q && !focus && ((q.type === "text" && !isMultiline) || standaloneChoice);
    const parsedCustom = parseCustomOptions(customText);
    const customError =
      canConfigureChoices && customMode
        ? validateCustomOptions(parsedCustom)
        : "";
    const choiceSourceValue = customMode ? "__custom__" : (q?.preset ?? "");
    const presetItems =
      q?.preset && !customMode ? (presets?.options[q.preset] ?? []) : [];
    const whenQuestion = q?.when
      ? draft.questions.find((t) => t.id === q.when)
      : undefined;
    const whenOptions = whenQuestion
      ? questionOptions(whenQuestion, fields(whenQuestion.id), presets)
      : [];
    const hasDependents =
      !!q &&
      draft.questions.some(
        (t) =>
          t.when === q.id ||
          (t.default_rules ?? []).some((r) => r.when === q.id),
      );
    const otherQuestions = q
      ? draft.questions.filter((t) => t.id !== q.id)
      : [];
    const optionsFor = (item: Question) =>
      questionOptions(item, item.id === q?.id ? shown : fields(item.id), presets);
    const rulesError = validateRules(draft.questions);
    const draftDateIssues = findDateIssues(draft.questions);
    const draftNormalizableCount = draftDateIssues.filter(
      (issue) => issue.normalized !== null,
    ).length;
    const draftImpossibleCount =
      draftDateIssues.length - draftNormalizableCount;
    const otherIssueQuestions = distinctIssueQuestions(draftDateIssues).filter(
      (item) => item.id !== selected,
    );
    const unsavedQuestionCount = countModifiedQuestions(draft);
    const showRepairBar =
      storedDateIssues.length > 0 ||
      pendingDraft !== null ||
      otherIssueQuestions.length > 0;
    const allQuestionsComplete = draft.questions.every(
      (item) =>
        item.group.trim() &&
        item.prompt.trim() &&
        defaultRulesValid(
          item.default_rules,
          draft.questions.filter((t) => t.id !== item.id),
        ),
    );
    const valid =
      shown.every(
        (f) =>
          draft.bindings[f.id].question || draft.bindings[f.id].reason?.trim(),
      ) &&
      !rulesError &&
      allQuestionsComplete &&
      (!q ||
        (!customError &&
          (!standaloneChoice || !!q.preset || parsedCustom.length >= 2)));
    return (
      <>
        <div className="row">
          <h2>{focus ? "Field mapping" : "Edit question"}</h2>
          <div className="grow" />
          <button
            className="plain"
            aria-label="Close editor"
            onClick={cancelRepairs}
          >
            <X />
          </button>
        </div>
        {showRepairBar && (
          <div
            className="notice"
            role="region"
            aria-label="Date repairs"
          >
            <b>
              {draftDateIssues.length > 0
                ? `${draftDateIssues.length} date ${draftDateIssues.length === 1 ? "issue" : "issues"} remaining`
                : "All date issues resolved"}
              {unsavedQuestionCount > 0 &&
                ` · ${unsavedQuestionCount} unsaved ${unsavedQuestionCount === 1 ? "question" : "questions"}`}
            </b>
            <div>
              {draftDateIssues.length > 0 ? (
                <>
                  {draftNormalizableCount > 0 &&
                    `${draftNormalizableCount} legacy ${draftNormalizableCount === 1 ? "date" : "dates"} can be normalized. `}
                  {draftImpossibleCount > 0 &&
                    `${draftImpossibleCount} impossible ${draftImpossibleCount === 1 ? "date requires" : "dates require"} manual correction.`}
                </>
              ) : (
                "Save revision to commit all corrections together, or cancel to discard."
              )}
            </div>
            <div className="row wrap">
              {storedNormalizableCount > 0 && draftNormalizableCount > 0 && (
                <button
                  type="button"
                  onClick={() => normalizeAllLegacy(draft, true)}
                >
                  Normalize all legacy dates ({draftNormalizableCount})
                </button>
              )}
              {otherIssueQuestions.map((item) => (
                <button
                  type="button"
                  key={item.id}
                  onClick={() => switchEditingQuestion(item.id)}
                >
                  Fix “{item.prompt}”
                </button>
              ))}
              <button type="button" onClick={keepEditsAndShowList}>
                All questions (keep edits)
              </button>
            </div>
          </div>
        )}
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
                    if (format !== q.format) {
                      q.default = "";
                      q.default_today = false;
                      q.default_rules = [];
                      if (format !== "text" && format !== "email") {
                        q.transform = "";
                      }
                    }
                    q.format = format;
                    if (format !== "text") {
                      q.preset = "";
                      q.options = [];
                      setCustomMode(false);
                      setCustomText("");
                    }
                    update();
                  }}
                />
              </label>
            )}
            {canConfigureChoices && q.format === "text" && (
              <div className="choice-config">
                <label>
                  Dropdown / multiple-choice list
                  <PresetSelect
                    ariaLabel="Choice list"
                    value={choiceSourceValue}
                    allowFreeText={!standaloneChoice}
                    jurisdiction={p.jurisdiction}
                    catalog={presets}
                    onChange={(next) => {
                      if (next === "__custom__") {
                        q.preset = "";
                        const initialOpts = q.options?.length
                          ? q.options
                          : [];
                        q.options = initialOpts;
                        if (
                          typeof q.default === "string" &&
                          q.default &&
                          !initialOpts.includes(q.default)
                        ) {
                          q.default = "";
                        }
                        if (q.default_rules?.length) {
                          q.default_rules = q.default_rules.map((r) =>
                            typeof r.value === "string" &&
                            r.value &&
                            !initialOpts.includes(r.value)
                              ? { ...r, value: "" }
                              : r,
                          );
                        }
                        setCustomMode(true);
                        setCustomText(initialOpts.join("\n"));
                      } else {
                        q.preset = next;
                        q.options = [];
                        const nextOpts = next ? (presets?.options[next] ?? []) : [];
                        if (
                          next &&
                          typeof q.default === "string" &&
                          q.default &&
                          !nextOpts.includes(q.default)
                        ) {
                          q.default = "";
                        }
                        if (next && q.default_rules?.length) {
                          q.default_rules = q.default_rules.map((r) =>
                            typeof r.value === "string" &&
                            r.value &&
                            !nextOpts.includes(r.value)
                              ? { ...r, value: "" }
                              : r,
                          );
                        }
                        setCustomMode(false);
                        setCustomText("");
                      }
                      update();
                    }}
                  />
                </label>
                {customMode ? (
                  <label>
                    Options (one per line)
                    <textarea
                      aria-label="Multiple-choice options"
                      rows={5}
                      placeholder={"Option 1\nOption 2"}
                      value={customText}
                      onChange={(e) => {
                        const raw = e.target.value;
                        setCustomText(raw);
                        q.preset = "";
                        const nextOpts = parseCustomOptions(raw);
                        q.options = nextOpts;
                        if (
                          typeof q.default === "string" &&
                          q.default &&
                          !nextOpts.includes(q.default)
                        ) {
                          q.default = "";
                        }
                        if (q.default_rules?.length) {
                          q.default_rules = q.default_rules.map((r) =>
                            typeof r.value === "string" &&
                            r.value &&
                            !nextOpts.includes(r.value)
                              ? { ...r, value: "" }
                              : r,
                          );
                        }
                        update();
                      }}
                    />
                    <small className={customError ? "choice-err" : ""}>
                      {customError || `${parsedCustom.length} options`}
                    </small>
                  </label>
                ) : (
                  q.preset && (
                    <div className="choice-preview">
                      <small>
                        {presetItems.length} options:{" "}
                        {presetItems.slice(0, 5).join(", ")}
                        {presetItems.length > 5 ? "…" : ""}
                      </small>
                      <button
                        type="button"
                        className="plain org-preview-link"
                        onClick={() => {
                          q.preset = "";
                          q.options = [...presetItems];
                          setCustomMode(true);
                          setCustomText(presetItems.join("\n"));
                          update();
                        }}
                      >
                        Customize list
                      </button>
                    </div>
                  )
                )}
              </div>
            )}
            {q.type === "text" &&
              (q.format === "text" || q.format === "email") && (
                <TextTransformSelect
                  value={q.transform}
                  onChange={(transform) => {
                    q.transform = transform;
                    update();
                  }}
                />
              )}
            <DefaultValueInput
              type={q.type}
              format={q.format}
              options={questionOptions(q, shown, presets)}
              multiline={isMultiline}
              value={q.default ?? ""}
              defaultToday={Boolean(q.default_today)}
              onChange={(patch) => {
                q.default = patch.default;
                q.default_today = patch.default_today;
                update();
              }}
            />
            <DefaultRulesEditor
              question={q}
              otherQuestions={otherQuestions}
              optionsFor={optionsFor}
              multiline={isMultiline}
              rules={q.default_rules ?? []}
              onChange={(nextRules) => {
                q.default_rules = nextRules;
                update();
              }}
            />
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
                    {visibilityOperatorsFor(whenQuestion).map((op) => (
                      <option key={op.value} value={op.value}>
                        {op.label}
                      </option>
                    ))}
                  </select>
                </label>
                {["equals", "not_equals", "contains"].includes(
                  q.operator ?? "",
                ) && (
                  <label>
                    Compare with
                    {q.operator !== "contains" && whenOptions.length > 0 ? (
                      <select
                        value={q.match ?? ""}
                        onChange={(e) => {
                          q.match = e.target.value;
                          update();
                        }}
                      >
                        <option value="">Choose an answer</option>
                        {whenOptions.map((k) => (
                          <option key={k} value={k}>
                            {k}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        maxLength={200}
                        placeholder={
                          whenQuestion?.format === "date"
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
                {whenQuestion?.format === "date" &&
                  (q.operator === "equals" || q.operator === "not_equals") &&
                  (() => {
                    const raw = (q.match ?? "").trim();
                    if (!raw || parseDateKey(raw)) return null;
                    const legacyIso = parseDateKey(raw, { allowLegacy: true });
                    if (legacyIso && storedNormalizableCount > 0) {
                      const canonical = toUSDate(legacyIso);
                      return (
                        <small className="warn" role="status">
                          Legacy date “{raw}” —{" "}
                          <button
                            type="button"
                            className="link"
                            onClick={() => {
                              q.match = canonical;
                              update();
                            }}
                          >
                            Update to {canonical}
                          </button>
                        </small>
                      );
                    }
                    return (
                      <small className="warn" role="status">
                        Invalid date “{raw}” — enter a valid date (MM/DD/YYYY or
                        YYYY-MM-DD).
                      </small>
                    );
                  })()}
              </>
            )}
          </>
        )}
        {shown.map((f) => {
          const b = draft.bindings[f.id];
          return (
            <div className="card" key={f.id}>
              <b>
                {p.word
                  ? "Word placeholder"
                  : Array.from(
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
        {rulesError && (
          <div role="alert" className="ai-error">
            {rulesError}
          </div>
        )}
        <div className="actions">
          {standaloneChoice && (
            <button
              type="button"
              className="destructive"
              disabled={hasDependents}
              title={
                hasDependents
                  ? "Remove show-if rules using this question first."
                  : "Delete this custom question"
              }
              onClick={() => {
                draft.questions = draft.questions.filter((t) => t.id !== q!.id);
                save(draft);
              }}
            >
              <Trash2 size={15} />
              Delete
            </button>
          )}
          <div className="grow" />
          <button onClick={cancelRepairs}>Cancel</button>
          <button
            className="primary"
            disabled={!valid}
            onClick={() => {
              const next = structuredClone(draft);
              const cur = next.questions.find((item) => item.id === selected);
              if (cur && !focus) {
                cur.review = false;
                flushCustomInto(next, cur.id);
              }
              commitSpec(next);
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
      {organizer.mode && (
        <Organize p={p} save={save} organizer={organizer} />
      )}
      {smart && (
        <SmartMapping {...{ p, fields, save }} close={() => setSmart(false)} />
      )}
      {addingChoice && (
        <AddChoiceModal
          p={p}
          defaultGroup={current?.group ?? spec.questions[0]?.group ?? "Other"}
          catalog={presets}
          save={save}
          select={(id) => select(id)}
          close={() => setAddingChoice(false)}
        />
      )}
      <div className="row wrap">
        <h2>Questions</h2>
        <em>{spec.questions.length}</em>
        <div className="grow" />
        <button type="button" onClick={() => setAddingChoice(true)}>
          <Plus />
          Add choice
        </button>
        {!p.flatSource && (
          <button className="tinted" onClick={() => setSmart(true)}>
            <Sparkles />
            Smart mapping
          </button>
        )}
      </div>
      <p>
        {p.word ? (
          p.fields.length + " Word fields · " + p.pages[0] + " locations"
        ) : (
          <>
            {p.fields.length} PDF field{p.fields.length === 1 ? "" : "s"} ·{" "}
            {p.pages.length} page{p.pages.length === 1 ? "" : "s"}
          </>
        )}{" "}
        · Select a question to see its destinations.
      </p>
      <div className="org-bar">
        <div className="row wrap">
          <button
            type="button"
            disabled={!spec.questions.length}
            onClick={organizer.startAnalyze}
          >
            <Sparkles />
            Organize with Jev
          </button>
          <small className="org-count">
            {spec.questions.length}{" "}
            {spec.questions.length === 1 ? "question" : "questions"}
            {p.parts?.length ? " · " + p.parts.length + " documents" : ""}
          </small>
          <div className="grow" />
          <button
            type="button"
            className="plain org-preview-link"
            disabled={!spec.questions.length}
            onClick={organizer.openPreview}
          >
            Preview data
          </button>
        </div>
        <small className="org-disclosure">
          Sends form metadata to TypeSafe and may incur charges. No answers or
          document pages are sent.
        </small>
      </div>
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
      {(() => {
        const listIssues = findDateIssues(workingSpec.questions);
        if (listIssues.length === 0 && pendingDraft === null) return null;
        const listNormalizable = listIssues.filter(
          (issue) => issue.normalized !== null,
        ).length;
        const listImpossible = listIssues.length - listNormalizable;
        const affectedQuestions = distinctIssueQuestions(listIssues);
        const modifiedCount = pendingDraft
          ? countModifiedQuestions(pendingDraft)
          : 0;
        const pendingRulesError = pendingDraft
          ? validateRules(pendingDraft.questions)
          : null;
        const canSavePending =
          pendingDraft !== null &&
          !pendingRulesError &&
          pendingDraft.questions.every(
            (item) =>
              item.group.trim() &&
              item.prompt.trim() &&
              defaultRulesValid(
                item.default_rules,
                pendingDraft.questions.filter((t) => t.id !== item.id),
              ),
          );
        return (
          <div className="notice" role="region" aria-label="Date repairs">
            <b>
              {listIssues.length > 0
                ? `${listIssues.length} date ${listIssues.length === 1 ? "issue needs" : "issues need"} repair across ${affectedQuestions.length} ${affectedQuestions.length === 1 ? "question" : "questions"}`
                : "All date issues resolved"}
              {modifiedCount > 0 &&
                ` · ${modifiedCount} unsaved ${modifiedCount === 1 ? "question" : "questions"}`}
            </b>
            <div>
              {listIssues.length > 0 ? (
                <>
                  {listNormalizable > 0 &&
                    `${listNormalizable} legacy ${listNormalizable === 1 ? "date" : "dates"} can be normalized. `}
                  {listImpossible > 0 &&
                    `${listImpossible} impossible ${listImpossible === 1 ? "date requires" : "dates require"} manual correction.`}
                </>
              ) : (
                "Save revision to apply all pending corrections together, or discard to leave the stored revision unchanged."
              )}
            </div>
            <div className="row wrap">
              {storedNormalizableCount > 0 && listNormalizable > 0 && (
                <button
                  type="button"
                  onClick={() => normalizeAllLegacy(workingSpec, false)}
                >
                  Normalize all legacy dates ({listNormalizable})
                </button>
              )}
              {affectedQuestions.map((item) => (
                <button
                  type="button"
                  key={item.id}
                  onClick={() => openQuestionForEdit(item.id)}
                >
                  Fix “{item.prompt}”
                </button>
              ))}
              {pendingDraft !== null && (
                <>
                  <button
                    type="button"
                    className="primary"
                    disabled={!canSavePending}
                    onClick={() => commitSpec(pendingDraft)}
                  >
                    Save revision
                  </button>
                  <button type="button" onClick={cancelRepairs}>
                    Discard repairs
                  </button>
                </>
              )}
            </div>
          </div>
        );
      })()}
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
      {(() => {
        const workingIssueIds = new Set(
          findDateIssues(workingSpec.questions).map((issue) => issue.questionId),
        );
        return filtered.map((q, i) => {
        const linked = fields(q.id).flatMap(locations);
        const origQ = spec.questions.find((item) => item.id === q.id);
        const hasPendingEdit =
          pendingDraft !== null &&
          (!origQ || JSON.stringify(origQ) !== JSON.stringify(q));
        const hasDateIssue = workingIssueIds.has(q.id);
        return (
          <div key={q.id}>
            {q.group !== filtered[i - 1]?.group && <h4>{q.group}</h4>}
            <div
              className={"question " + (q.id === selected ? "selected" : "")}
            >
              <button className="qtitle" onClick={() => select(q.id)}>
                {q.type === "check" ? (
                  <SquareCheckBig />
                ) : q.type === "choice" || q.preset || q.options?.length ? (
                  <ListChecks />
                ) : (
                  <Type />
                )}
                <span className="grow">
                  {q.prompt}
                  {q.required ? " *" : ""}
                </span>
                {q.preset ? (
                  <small>{presetLabel(q.preset, presets)}</small>
                ) : q.options?.length ? (
                  <small>{q.options.length} choices</small>
                ) : (
                  q.format !== "text" && <small>{q.format}</small>
                )}
                {(q.review || hasDateIssue) && <AlertTriangle color="#b66412" />}
                {hasDateIssue && <small className="warn">Fix date</small>}
                {hasPendingEdit && <small>Unsaved</small>}
                {defaultBadge(q) && <small>{defaultBadge(q)}</small>}
                {!!q.default_rules?.length && <small>Default rules</small>}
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
                      <span>
                        {p.word
                          ? "#" + (Number(f.locationId?.split("-").pop()) + 1)
                          : "p" + f.page}
                      </span>
                      {f.name}
                      {f.option ? " · " + f.option : ""}
                    </button>
                  ))}
                  {q.preset && (
                    <p>
                      Dropdown · {presetLabel(q.preset, presets)} (
                      {(presets?.options[q.preset] ?? []).length} options)
                    </p>
                  )}
                  {!q.preset && !!q.options?.length && (
                    <p>
                      Dropdown · {q.options.length} custom options (
                      {q.options.slice(0, 4).join(", ")}
                      {q.options.length > 4 ? "…" : ""})
                    </p>
                  )}
                  {defaultSummary(q) && (
                    <p>Default · {defaultSummary(q)}</p>
                  )}
                  {q.transform && (
                    <p>Text transform · {transformLabel(q.transform)}</p>
                  )}
                  {(q.default_rules ?? []).map((rule, rIdx) => (
                    <p key={rIdx}>
                      {describeDefaultRule(rule, q, workingSpec.questions)}
                    </p>
                  ))}
                  {q.when && (
                    <p>
                      Shown when{" "}
                      {workingSpec.questions.find((t) => t.id === q.when)?.prompt} ·{" "}
                      {(q.operator ?? "checked").replace("_", " ")} {q.match}
                    </p>
                  )}
                  {!linked.length && (
                    <p>
                      {q.type === "choice"
                        ? "Interview-only multiple-choice question."
                        : "Controls follow-up questions."}
                    </p>
                  )}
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
                      disabled={idx === workingSpec.questions.length - 1}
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
      });
      })()}
      {!filtered.length && <p>No matching questions.</p>}
    </>
  );
}
