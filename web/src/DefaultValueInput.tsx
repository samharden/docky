import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import {
  NO_MATCH_OPERATORS,
  OPERATOR_LABELS,
  TEXT_TRANSFORM_LABELS,
  parseDateKey,
  ruleOperatorsFor,
  toISODate,
  toUSDate,
  type DefaultOperator,
  type DefaultRule,
  type Format,
  type Question,
  type TextTransform,
} from "./types";

function LegacyDateHint({
  raw,
  disabled,
  onNormalize,
}: {
  raw: string;
  disabled?: boolean;
  onNormalize: (canonicalUS: string) => void;
}) {
  const trimmed = raw.trim();
  if (!trimmed || parseDateKey(trimmed)) return null;
  const legacyIso = parseDateKey(trimmed, { allowLegacy: true });
  if (legacyIso) {
    const canonical = toUSDate(legacyIso);
    return (
      <small className="warn" role="status">
        Legacy date “{trimmed}” —{" "}
        <button
          type="button"
          className="link"
          disabled={disabled}
          onClick={() => onNormalize(canonical)}
        >
          Update to {canonical}
        </button>
      </small>
    );
  }
  return (
    <small className="warn" role="status">
      Invalid stored date “{trimmed}” — choose a valid date.
    </small>
  );
}

export { NO_MATCH_OPERATORS, TEXT_TRANSFORM_LABELS, ruleOperatorsFor };

export function transformLabel(t?: TextTransform): string {
  return t ? (TEXT_TRANSFORM_LABELS[t] ?? "") : "";
}

export function TextTransformSelect({
  value,
  disabled,
  onChange,
}: {
  value?: TextTransform;
  disabled?: boolean;
  onChange: (next: TextTransform) => void;
}) {
  return (
    <label>
      Text transform
      <select
        aria-label="Text transform"
        disabled={disabled}
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value as TextTransform)}
      >
        {(Object.entries(TEXT_TRANSFORM_LABELS) as [TextTransform, string][]).map(
          ([k, label]) => (
            <option key={k || "none"} value={k}>
              {label}
            </option>
          ),
        )}
      </select>
    </label>
  );
}

export function defaultRulesValid(
  rules: DefaultRule[] | undefined,
  otherQuestions: Question[],
): boolean {
  if (!rules?.length) return true;
  const byId = new Map(otherQuestions.map((q) => [q.id, q]));
  return rules.every((rule) => {
    const parent = byId.get(rule.when);
    if (!parent) return false;
    const ops = ruleOperatorsFor(parent);
    if (!ops.some((o) => o.value === rule.operator)) return false;
    if (!NO_MATCH_OPERATORS.has(rule.operator) && !rule.match.trim()) {
      return false;
    }
    return true;
  });
}

export function describeDefaultRule(
  rule: DefaultRule,
  target: Question,
  questions: Question[],
): string {
  const parent = questions.find((item) => item.id === rule.when);
  const parentName = parent?.prompt ?? rule.when;
  const opText = (OPERATOR_LABELS[rule.operator] ?? rule.operator).toLowerCase();
  const cond = NO_MATCH_OPERATORS.has(rule.operator)
    ? `${parentName} ${opText}`
    : `${parentName} ${opText} ${rule.match}`;
  const val =
    target.type === "check"
      ? rule.value === true
        ? "Checked"
        : "Unchecked"
      : target.type === "text" && target.format === "date" && rule.value_today
        ? "Today’s date"
        : typeof rule.value === "string" && rule.value.trim()
          ? `“${rule.value.trim()}”`
          : "Blank";
  return `Default ${val} when ${cond}`;
}

export function defaultBadge(q: Question): string {
  if (q.type === "text" && q.format === "date" && q.default_today) {
    return "Today";
  }
  if (q.type === "check" && q.default === true) return "Default";
  if (typeof q.default === "string" && q.default.trim()) return "Default";
  return "";
}

export function defaultSummary(q: Question): string {
  if (q.type === "text" && q.format === "date" && q.default_today) {
    return "Today’s date";
  }
  if (q.type === "check" && q.default === true) return "Checked";
  if (typeof q.default === "string" && q.default.trim()) {
    return q.default.trim();
  }
  return "";
}

export function DefaultValueInput({
  type,
  format,
  options,
  multiline,
  value,
  defaultToday,
  disabled,
  onChange,
}: {
  type: Question["type"];
  format: Format;
  options?: string[];
  multiline?: boolean;
  value: string | boolean;
  defaultToday: boolean;
  disabled?: boolean;
  onChange: (patch: { default: string | boolean; default_today: boolean }) => void;
}) {
  if (type === "check") {
    return (
      <label className="check">
        <input
          type="checkbox"
          checked={value === true}
          disabled={disabled}
          onChange={(e) =>
            onChange({ default: e.target.checked, default_today: false })
          }
        />
        Checked by default
      </label>
    );
  }

  if (type === "text" && format === "date") {
    return (
      <>
        <label className="check">
          <input
            type="checkbox"
            checked={defaultToday}
            disabled={disabled}
            onChange={(e) =>
              onChange({
                default: e.target.checked
                  ? ""
                  : typeof value === "string"
                    ? value
                    : "",
                default_today: e.target.checked,
              })
            }
          />
          Default to today’s date
        </label>
        {!defaultToday && (
          <>
            <label>
              Default value
              <input
                aria-label="Default value"
                type="date"
                disabled={disabled}
                value={
                  typeof value === "string"
                    ? toISODate(value, { allowLegacy: true })
                    : ""
                }
                onChange={(e) =>
                  onChange({
                    default: e.target.value ? toUSDate(e.target.value) : "",
                    default_today: false,
                  })
                }
              />
            </label>
            {typeof value === "string" && (
              <LegacyDateHint
                raw={value}
                disabled={disabled}
                onNormalize={(canonical) =>
                  onChange({ default: canonical, default_today: false })
                }
              />
            )}
          </>
        )}
      </>
    );
  }

  if (options && options.length > 0) {
    const strVal = typeof value === "string" ? value : "";
    return (
      <label>
        Default value
        <select
          aria-label="Default value"
          disabled={disabled}
          value={options.includes(strVal) ? strVal : ""}
          onChange={(e) =>
            onChange({ default: e.target.value, default_today: false })
          }
        >
          <option value="">No default</option>
          {options.map((opt) => (
            <option key={opt} value={opt}>
              {opt}
            </option>
          ))}
        </select>
      </label>
    );
  }

  if (type === "text" && format === "text" && multiline) {
    return (
      <label>
        Default value
        <textarea
          aria-label="Default value"
          rows={3}
          maxLength={1500}
          placeholder="Optional default answer"
          disabled={disabled}
          value={typeof value === "string" ? value : ""}
          onChange={(e) =>
            onChange({ default: e.target.value, default_today: false })
          }
        />
      </label>
    );
  }

  return (
    <label>
      Default value
      <input
        aria-label="Default value"
        type={format === "email" ? "email" : format === "phone" ? "tel" : "text"}
        inputMode={
          format === "number" || format === "currency" ? "decimal" : undefined
        }
        maxLength={1500}
        placeholder={
          format === "currency"
            ? "Optional default (e.g., 250.00)"
            : format === "email"
              ? "Optional default (e.g., info@example.com)"
              : format === "phone"
                ? "Optional default (e.g., 555-0100)"
                : "Optional default answer"
        }
        disabled={disabled}
        value={typeof value === "string" ? value : ""}
        onChange={(e) =>
          onChange({ default: e.target.value, default_today: false })
        }
      />
    </label>
  );
}

export function DefaultRulesEditor({
  question,
  otherQuestions,
  optionsFor,
  multiline,
  rules,
  onChange,
}: {
  question: Question;
  otherQuestions: Question[];
  optionsFor: (q: Question) => string[];
  multiline?: boolean;
  rules: DefaultRule[];
  onChange: (next: DefaultRule[]) => void;
}) {
  const targetOpts = optionsFor(question);

  function addRule() {
    const first = otherQuestions[0];
    if (!first) return;
    const ops = ruleOperatorsFor(first);
    const next: DefaultRule = {
      when: first.id,
      operator: ops[0].value,
      match: "",
      value: question.type === "check" ? true : "",
      value_today: false,
    };
    onChange([...rules, next]);
  }

  function updateRule(idx: number, patch: Partial<DefaultRule>) {
    onChange(rules.map((r, i) => (i === idx ? { ...r, ...patch } : r)));
  }

  function removeRule(idx: number) {
    onChange(rules.filter((_, i) => i !== idx));
  }

  function moveRule(idx: number, delta: number) {
    const next = [...rules];
    const [item] = next.splice(idx, 1);
    next.splice(idx + delta, 0, item);
    onChange(next);
  }

  return (
    <div className="default-rules-box">
      <div className="row wrap">
        <span className="default-rules-heading">Conditional defaults</span>
        <div className="grow" />
        <button
          type="button"
          disabled={!otherQuestions.length || rules.length >= 20}
          onClick={addRule}
        >
          <Plus size={14} />
          Add default rule
        </button>
      </div>
      {rules.length > 0 && (
        <small>
          First matching rule sets this field until the interviewee edits it.
          Falls back to the default value above.
        </small>
      )}
      {rules.map((rule, idx) => {
        const parent = otherQuestions.find((t) => t.id === rule.when);
        const ops = ruleOperatorsFor(parent);
        const parentOpts = parent ? optionsFor(parent) : [];
        const needsMatch = !NO_MATCH_OPERATORS.has(rule.operator);
        const num = idx + 1;
        return (
          <div className="card default-rule-card" key={idx}>
            <div className="row">
              <b>Rule {num}</b>
              <div className="grow" />
              {rules.length > 1 && (
                <>
                  <button
                    type="button"
                    className="plain"
                    aria-label={`Move rule ${num} up`}
                    disabled={idx === 0}
                    onClick={() => moveRule(idx, -1)}
                  >
                    <ArrowUp size={14} />
                  </button>
                  <button
                    type="button"
                    className="plain"
                    aria-label={`Move rule ${num} down`}
                    disabled={idx === rules.length - 1}
                    onClick={() => moveRule(idx, 1)}
                  >
                    <ArrowDown size={14} />
                  </button>
                </>
              )}
              <button
                type="button"
                className="plain"
                aria-label={`Remove rule ${num}`}
                onClick={() => removeRule(idx)}
              >
                <Trash2 size={14} />
              </button>
            </div>
            <label>
              When
              <select
                aria-label={`Rule ${num} question`}
                value={rule.when}
                onChange={(e) => {
                  const nextParent = otherQuestions.find(
                    (t) => t.id === e.target.value,
                  );
                  const nextOps = ruleOperatorsFor(nextParent);
                  updateRule(idx, {
                    when: e.target.value,
                    operator: nextOps[0].value,
                    match: "",
                  });
                }}
              >
                {otherQuestions.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.prompt}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Condition
              <select
                aria-label={`Rule ${num} condition`}
                value={rule.operator}
                onChange={(e) => {
                  const op = e.target.value as DefaultOperator;
                  updateRule(idx, {
                    operator: op,
                    match: NO_MATCH_OPERATORS.has(op) ? "" : rule.match,
                  });
                }}
              >
                {ops.map((op) => (
                  <option key={op.value} value={op.value}>
                    {op.label}
                  </option>
                ))}
              </select>
            </label>
            {needsMatch && (
              <>
                <label>
                  Compare with
                  {parent?.type === "text" && parent.format === "date" ? (
                    <input
                      aria-label={`Rule ${num} match`}
                      type="date"
                      value={toISODate(rule.match, { allowLegacy: true })}
                      onChange={(e) =>
                        updateRule(idx, {
                          match: e.target.value ? toUSDate(e.target.value) : "",
                        })
                      }
                    />
                  ) : rule.operator !== "contains" && parentOpts.length > 0 ? (
                    <select
                      aria-label={`Rule ${num} match`}
                      value={rule.match}
                      onChange={(e) =>
                        updateRule(idx, { match: e.target.value })
                      }
                    >
                      <option value="">Choose an answer</option>
                      {parentOpts.map((opt) => (
                        <option key={opt} value={opt}>
                          {opt}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      aria-label={`Rule ${num} match`}
                      maxLength={200}
                      inputMode={
                        parent?.format === "number" ||
                        parent?.format === "currency"
                          ? "decimal"
                          : undefined
                      }
                      placeholder={
                        parent?.format === "currency"
                          ? "e.g., 500.00"
                          : parent?.format === "number"
                            ? "e.g., 10"
                            : "Answer to compare"
                      }
                      value={rule.match}
                      onChange={(e) =>
                        updateRule(idx, { match: e.target.value })
                      }
                    />
                  )}
                </label>
                {parent?.type === "text" && parent.format === "date" && (
                  <LegacyDateHint
                    raw={rule.match}
                    onNormalize={(canonical) =>
                      updateRule(idx, { match: canonical })
                    }
                  />
                )}
              </>
            )}
            {question.type === "check" ? (
              <label>
                Set default to
                <select
                  aria-label={`Rule ${num} default`}
                  value={rule.value === true ? "true" : "false"}
                  onChange={(e) =>
                    updateRule(idx, {
                      value: e.target.value === "true",
                      value_today: false,
                    })
                  }
                >
                  <option value="true">Checked</option>
                  <option value="false">Unchecked</option>
                </select>
              </label>
            ) : question.type === "text" && question.format === "date" ? (
              <>
                <label className="check">
                  <input
                    type="checkbox"
                    aria-label={`Rule ${num} default to today’s date`}
                    checked={Boolean(rule.value_today)}
                    onChange={(e) =>
                      updateRule(idx, {
                        value_today: e.target.checked,
                        value: e.target.checked
                          ? ""
                          : typeof rule.value === "string"
                            ? rule.value
                            : "",
                      })
                    }
                  />
                  Default to today’s date
                </label>
                {!rule.value_today && (
                  <>
                    <label>
                      Set default to
                      <input
                        aria-label={`Rule ${num} default`}
                        type="date"
                        value={
                          typeof rule.value === "string"
                            ? toISODate(rule.value, { allowLegacy: true })
                            : ""
                        }
                        onChange={(e) =>
                          updateRule(idx, {
                            value: e.target.value ? toUSDate(e.target.value) : "",
                            value_today: false,
                          })
                        }
                      />
                    </label>
                    {typeof rule.value === "string" && (
                      <LegacyDateHint
                        raw={rule.value}
                        onNormalize={(canonical) =>
                          updateRule(idx, {
                            value: canonical,
                            value_today: false,
                          })
                        }
                      />
                    )}
                  </>
                )}
              </>
            ) : targetOpts.length > 0 ? (
              <label>
                Set default to
                <select
                  aria-label={`Rule ${num} default`}
                  value={
                    typeof rule.value === "string" &&
                    targetOpts.includes(rule.value)
                      ? rule.value
                      : ""
                  }
                  onChange={(e) =>
                    updateRule(idx, {
                      value: e.target.value,
                      value_today: false,
                    })
                  }
                >
                  <option value="">Leave blank</option>
                  {targetOpts.map((opt) => (
                    <option key={opt} value={opt}>
                      {opt}
                    </option>
                  ))}
                </select>
              </label>
            ) : multiline ? (
              <label>
                Set default to
                <textarea
                  aria-label={`Rule ${num} default`}
                  rows={2}
                  maxLength={1500}
                  placeholder="Default value (or leave blank)"
                  value={typeof rule.value === "string" ? rule.value : ""}
                  onChange={(e) =>
                    updateRule(idx, {
                      value: e.target.value,
                      value_today: false,
                    })
                  }
                />
              </label>
            ) : (
              <label>
                Set default to
                <input
                  aria-label={`Rule ${num} default`}
                  type={
                    question.format === "email"
                      ? "email"
                      : question.format === "phone"
                        ? "tel"
                        : "text"
                  }
                  inputMode={
                    question.format === "number" ||
                    question.format === "currency"
                      ? "decimal"
                      : undefined
                  }
                  maxLength={1500}
                  placeholder="Default value (or leave blank)"
                  value={typeof rule.value === "string" ? rule.value : ""}
                  onChange={(e) =>
                    updateRule(idx, {
                      value: e.target.value,
                      value_today: false,
                    })
                  }
                />
              </label>
            )}
          </div>
        );
      })}
    </div>
  );
}
