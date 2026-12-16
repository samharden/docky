export const MAX_QUESTIONS = 600;
export const MAX_DEFAULT_RULES = 20;

export const TEXT_TRANSFORM_LABELS = Object.freeze({
  "": "None (as entered)",
  upper: "UPPERCASE",
  lower: "lowercase",
  capitalize: "Capitalize first letter",
  title: "Title Case (Each Word)",
});

export const NO_MATCH_OPERATORS = new Set([
  "checked",
  "unchecked",
  "answered",
  "is_today",
  "before_today",
  "after_today",
]);

export const OPERATOR_LABELS = Object.freeze({
  checked: "Is checked",
  unchecked: "Is unchecked",
  answered: "Has an answer",
  equals: "Equals",
  not_equals: "Does not equal",
  contains: "Contains",
  before: "Is before",
  after: "Is after",
  on_or_before: "On or before",
  on_or_after: "On or after",
  is_today: "Is today",
  before_today: "Is before today",
  after_today: "Is after today",
  greater_than: "Greater than",
  less_than: "Less than",
  at_least: "At least (≥)",
  at_most: "At most (≤)",
});

const NUMBER_RE = /^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$/;
const CURRENCY_RE = /^-?\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?$/;
const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const US_DATE_RE = /^(\d{2})\/(\d{2})\/(\d{4})$/;
const LEGACY_ISO_DATE_RE = /^(\d{4})-(\d{1,2})-(\d{1,2})$/;
const LEGACY_US_DATE_RE = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/;
const DAYS_IN_MONTH = [0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

function isLeapYear(year) {
  return (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
}

function daysInMonth(year, month) {
  if (month === 2 && isLeapYear(year)) return 29;
  return DAYS_IN_MONTH[month] || 0;
}

export function localTodayISO(now = new Date()) {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${String(y).padStart(4, "0")}-${m}-${d}`;
}

export function parseDateKey(value, options = {}) {
  if (typeof value !== "string") return null;
  const s = value.trim();
  const allowLegacy = Boolean(options?.allowLegacy);
  const isoRe = allowLegacy ? LEGACY_ISO_DATE_RE : ISO_DATE_RE;
  const usRe = allowLegacy ? LEGACY_US_DATE_RE : US_DATE_RE;
  let y = 0;
  let m = 0;
  let d = 0;
  const iso = isoRe.exec(s);
  if (iso) {
    y = Number(iso[1]);
    m = Number(iso[2]);
    d = Number(iso[3]);
  } else {
    const us = usRe.exec(s);
    if (!us) return null;
    m = Number(us[1]);
    d = Number(us[2]);
    y = Number(us[3]);
  }
  if (y < 1 || y > 9999 || m < 1 || m > 12) return null;
  if (d < 1 || d > daysInMonth(y, m)) return null;
  return `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

export function toISODate(value, options = {}) {
  return parseDateKey(value, options) ?? "";
}

export function toUSDate(value, options = {}) {
  if (typeof value !== "string") return "";
  const key = parseDateKey(value, options);
  if (key) {
    return `${key.slice(5, 7)}/${key.slice(8, 10)}/${key.slice(0, 4)}`;
  }
  return value.trim();
}

export function parseDecimal(value, format = "number") {
  if (typeof value !== "string") return null;
  const s = value.trim();
  if (!s) return null;
  const re = format === "currency" ? CURRENCY_RE : NUMBER_RE;
  if (!re.test(s)) return null;
  let cleaned = s;
  let neg = false;
  if (cleaned.startsWith("-")) {
    neg = true;
    cleaned = cleaned.slice(1);
  } else if (cleaned.startsWith("+")) {
    cleaned = cleaned.slice(1);
  }
  cleaned = cleaned.replace(/[$,]/g, "");
  const dot = cleaned.indexOf(".");
  const intPart = (dot === -1 ? cleaned : cleaned.slice(0, dot)) || "0";
  const fracPart = dot === -1 ? "" : cleaned.slice(dot + 1);
  return { neg, intPart, fracPart };
}

function compareDecimals(a, b) {
  const scale = Math.max(a.fracPart.length, b.fracPart.length);
  const av =
    (a.neg ? -1n : 1n) * BigInt(a.intPart + a.fracPart.padEnd(scale, "0"));
  const bv =
    (b.neg ? -1n : 1n) * BigInt(b.intPart + b.fracPart.padEnd(scale, "0"));
  if (av < bv) return -1;
  if (av > bv) return 1;
  return 0;
}

export function applyTextTransform(value, transform) {
  if (!value || !transform) return value;
  if (transform === "upper") return value.toUpperCase();
  if (transform === "lower") return value.toLowerCase();
  if (transform === "capitalize") {
    return value.replace(/\p{L}/u, (ch) => ch.toUpperCase());
  }
  if (transform === "title") {
    return value.replace(
      /\p{L}[\p{L}'’]*/gu,
      (word) => word[0].toUpperCase() + word.slice(1).toLowerCase(),
    );
  }
  return value;
}

export function visibilityOperatorsFor(parent) {
  const ops =
    parent?.type === "check"
      ? ["checked", "unchecked"]
      : ["answered", "equals", "not_equals", "contains"];
  return ops.map((value) => ({ value, label: OPERATOR_LABELS[value] }));
}

export function ruleOperatorsFor(parent) {
  const ops =
    parent?.type === "check"
      ? ["checked", "unchecked"]
      : parent?.type === "text" && parent.format === "date"
        ? [
            "equals",
            "not_equals",
            "before",
            "after",
            "on_or_before",
            "on_or_after",
            "is_today",
            "before_today",
            "after_today",
            "answered",
          ]
        : parent?.type === "text" &&
            (parent.format === "number" || parent.format === "currency")
          ? [
              "equals",
              "not_equals",
              "greater_than",
              "less_than",
              "at_least",
              "at_most",
              "answered",
            ]
          : ["equals", "not_equals", "contains", "answered"];
  return ops.map((value) => ({ value, label: OPERATOR_LABELS[value] }));
}

function freezeQuestion(raw) {
  const rules = Array.isArray(raw.default_rules)
    ? raw.default_rules.map((r) =>
        Object.freeze({
          when: typeof r.when === "string" ? r.when : "",
          operator: r.operator ?? "equals",
          match: typeof r.match === "string" ? r.match : "",
          value: typeof r.value === "boolean" || typeof r.value === "string" ? r.value : "",
          value_today: Boolean(r.value_today),
        }),
      )
    : [];
  return Object.freeze({
    id: raw.id,
    prompt: typeof raw.prompt === "string" ? raw.prompt : raw.id,
    group: typeof raw.group === "string" ? raw.group : "",
    type: raw.type,
    format: raw.format ?? "text",
    transform: raw.transform ?? "",
    preset: raw.preset ?? "",
    options: Array.isArray(raw.options) ? Object.freeze([...raw.options]) : Object.freeze([]),
    required: Boolean(raw.required),
    when: typeof raw.when === "string" ? raw.when : "",
    operator: raw.operator ?? "checked",
    match: typeof raw.match === "string" ? raw.match : "",
    default:
      typeof raw.default === "boolean" || typeof raw.default === "string"
        ? raw.default
        : "",
    default_today: Boolean(raw.default_today),
    default_rules: Object.freeze(rules),
  });
}

export function compile(questions) {
  if (!Array.isArray(questions)) {
    throw new Error("Questions must be a list.");
  }
  if (questions.length > MAX_QUESTIONS) {
    throw new Error(`Use at most ${MAX_QUESTIONS} questions.`);
  }

  const byId = new Map();
  const indexOf = new Map();
  const authoredOrder = [];
  const normalized = [];

  for (let i = 0; i < questions.length; i++) {
    const raw = questions[i];
    if (!raw || typeof raw.id !== "string" || !raw.id) {
      throw new Error("Each question must have a valid ID.");
    }
    if (byId.has(raw.id)) {
      throw new Error(`Duplicate question ID: ${raw.id}.`);
    }
    const rules = Array.isArray(raw.default_rules) ? raw.default_rules : [];
    if (rules.length > MAX_DEFAULT_RULES) {
      throw new Error(
        `Use at most ${MAX_DEFAULT_RULES} conditional default rules per question.`,
      );
    }
    const q = freezeQuestion(raw);
    byId.set(q.id, q);
    indexOf.set(q.id, i);
    authoredOrder.push(q.id);
    normalized.push(q);
  }

  const dependents = new Map();
  const inDegree = new Map();
  for (const id of authoredOrder) {
    dependents.set(id, []);
    inDegree.set(id, 0);
  }

  for (const q of normalized) {
    const deps = new Set();
    if (q.when) {
      if (q.when === q.id) {
        throw new Error("A question cannot depend on itself, even indirectly.");
      }
      if (!byId.has(q.when)) {
        throw new Error(`Question “${q.prompt}” references a missing controller (${q.when}).`);
      }
      deps.add(q.when);
    }
    for (const rule of q.default_rules) {
      if (!rule.when || !byId.has(rule.when)) {
        throw new Error(
          `Default rule on “${q.prompt}” references a missing question (${rule.when || "none"}).`,
        );
      }
      if (rule.when === q.id) {
        throw new Error("A question cannot depend on itself, even indirectly.");
      }
      deps.add(rule.when);
    }
    inDegree.set(q.id, deps.size);
    for (const dep of deps) {
      dependents.get(dep).push(q.id);
    }
  }

  // Stable topological sort ordered by authored index when multiple nodes are ready.
  const ready = [];
  for (const id of authoredOrder) {
    if (inDegree.get(id) === 0) ready.push(id);
  }
  const evalOrder = [];
  while (ready.length > 0) {
    const id = ready.shift();
    evalOrder.push(id);
    for (const next of dependents.get(id)) {
      const deg = inDegree.get(next) - 1;
      inDegree.set(next, deg);
      if (deg === 0) {
        const nextIdx = indexOf.get(next);
        let pos = ready.length;
        for (let i = 0; i < ready.length; i++) {
          if (indexOf.get(ready[i]) > nextIdx) {
            pos = i;
            break;
          }
        }
        ready.splice(pos, 0, next);
      }
    }
  }

  if (evalOrder.length !== normalized.length) {
    throw new Error("A question cannot depend on itself, even indirectly.");
  }

  return Object.freeze({
    questions: Object.freeze(normalized),
    byId,
    authoredOrder: Object.freeze(authoredOrder),
    evalOrder: Object.freeze(evalOrder),
  });
}

export function validateRules(questions) {
  let plan;
  try {
    plan = compile(questions);
  } catch (err) {
    return err instanceof Error ? err.message : "Invalid interview rules.";
  }

  for (const q of plan.questions) {
    if (
      q.type === "text" &&
      q.format === "date" &&
      !q.default_today &&
      typeof q.default === "string" &&
      q.default.trim() &&
      !parseDateKey(q.default.trim())
    ) {
      return `Use a valid date (MM/DD/YYYY or YYYY-MM-DD) for ${q.prompt}.`;
    }
    if (q.when) {
      const parent = plan.byId.get(q.when);
      const allowed = new Set(visibilityOperatorsFor(parent).map((o) => o.value));
      if (!allowed.has(q.operator)) {
        return `Choose a valid comparison for ${parent.prompt} in ${q.prompt}.`;
      }
      if (!NO_MATCH_OPERATORS.has(q.operator)) {
        const m = q.match.trim();
        if (!m) {
          return `Enter the answer to compare for ${q.prompt}.`;
        }
        if (
          parent.type === "text" &&
          parent.format === "date" &&
          (q.operator === "equals" || q.operator === "not_equals") &&
          !parseDateKey(m)
        ) {
          return `Use a valid date (MM/DD/YYYY or YYYY-MM-DD) for ${parent.prompt} in ${q.prompt}.`;
        }
      }
    }
    for (const rule of q.default_rules) {
      const parent = plan.byId.get(rule.when);
      const allowed = new Set(ruleOperatorsFor(parent).map((o) => o.value));
      if (!allowed.has(rule.operator)) {
        return `Choose a valid comparison for ${parent.prompt} in ${q.prompt}.`;
      }
      if (!NO_MATCH_OPERATORS.has(rule.operator)) {
        const m = rule.match.trim();
        if (!m) {
          return `Enter a comparison value for ${q.prompt}.`;
        }
        if (parent.type === "text" && parent.format === "date" && !parseDateKey(m)) {
          return `Use a valid date (MM/DD/YYYY) for ${parent.prompt} in ${q.prompt}.`;
        }
        if (
          parent.type === "text" &&
          (parent.format === "number" || parent.format === "currency") &&
          !parseDecimal(m, parent.format)
        ) {
          return `Check the ${parent.format} comparison for ${parent.prompt} in ${q.prompt}.`;
        }
      }
      if (
        q.type === "text" &&
        q.format === "date" &&
        !rule.value_today &&
        typeof rule.value === "string" &&
        rule.value.trim() &&
        !parseDateKey(rule.value.trim())
      ) {
        return `Use a valid date (MM/DD/YYYY or YYYY-MM-DD) for ${q.prompt}.`;
      }
    }
  }
  return null;
}

export function findDateIssues(questions) {
  if (!Array.isArray(questions)) return [];
  const byId = new Map();
  for (const q of questions) {
    if (q && typeof q.id === "string" && q.id) {
      byId.set(q.id, q);
    }
  }
  const issues = [];
  const pushIssue = (q, location, raw, ruleIndex) => {
    const legacyIso = parseDateKey(raw, { allowLegacy: true });
    issues.push({
      questionId: q.id,
      questionPrompt: typeof q.prompt === "string" && q.prompt ? q.prompt : q.id,
      location,
      ...(ruleIndex !== undefined ? { ruleIndex } : {}),
      raw,
      normalized: legacyIso ? toUSDate(legacyIso) : null,
    });
  };

  for (const q of questions) {
    if (!q || typeof q.id !== "string" || !q.id) continue;
    const fmt = q.format ?? "text";
    if (
      q.type === "text" &&
      fmt === "date" &&
      !q.default_today &&
      typeof q.default === "string"
    ) {
      const raw = q.default.trim();
      if (raw && !parseDateKey(raw)) {
        pushIssue(q, "default", raw);
      }
    }
    if (
      q.when &&
      byId.has(q.when) &&
      (q.operator === "equals" || q.operator === "not_equals")
    ) {
      const parent = byId.get(q.when);
      if (parent.type === "text" && (parent.format ?? "text") === "date") {
        const raw = typeof q.match === "string" ? q.match.trim() : "";
        if (raw && !parseDateKey(raw)) {
          pushIssue(q, "visibility", raw);
        }
      }
    }
    const rules = Array.isArray(q.default_rules) ? q.default_rules : [];
    for (let idx = 0; idx < rules.length; idx++) {
      const rule = rules[idx];
      if (!rule) continue;
      const parent = byId.get(rule.when);
      if (
        parent &&
        parent.type === "text" &&
        (parent.format ?? "text") === "date" &&
        !NO_MATCH_OPERATORS.has(rule.operator)
      ) {
        const raw = typeof rule.match === "string" ? rule.match.trim() : "";
        if (raw && !parseDateKey(raw)) {
          pushIssue(q, "rule_match", raw, idx);
        }
      }
      if (
        q.type === "text" &&
        fmt === "date" &&
        !rule.value_today &&
        typeof rule.value === "string"
      ) {
        const raw = rule.value.trim();
        if (raw && !parseDateKey(raw)) {
          pushIssue(q, "rule_value", raw, idx);
        }
      }
    }
  }
  return issues;
}

export function normalizeLegacyDates(questions) {
  if (!Array.isArray(questions)) return { questions: [], count: 0 };
  const byId = new Map();
  for (const q of questions) {
    if (q && typeof q.id === "string" && q.id) {
      byId.set(q.id, q);
    }
  }
  let count = 0;
  const normalizeOne = (raw) => {
    if (typeof raw !== "string") return raw;
    const trimmed = raw.trim();
    if (!trimmed || parseDateKey(trimmed)) return raw;
    const legacyIso = parseDateKey(trimmed, { allowLegacy: true });
    if (!legacyIso) return raw;
    count += 1;
    return toUSDate(legacyIso);
  };

  const nextQuestions = questions.map((q) => {
    if (!q || typeof q.id !== "string" || !q.id) return q;
    const fmt = q.format ?? "text";
    let changed = false;
    let nextDefault = q.default;
    let nextMatch = q.match;
    let nextRules = q.default_rules;

    if (
      q.type === "text" &&
      fmt === "date" &&
      !q.default_today &&
      typeof q.default === "string"
    ) {
      const updated = normalizeOne(q.default);
      if (updated !== q.default) {
        nextDefault = updated;
        changed = true;
      }
    }
    if (
      q.when &&
      byId.has(q.when) &&
      (q.operator === "equals" || q.operator === "not_equals")
    ) {
      const parent = byId.get(q.when);
      if (
        parent.type === "text" &&
        (parent.format ?? "text") === "date" &&
        typeof q.match === "string"
      ) {
        const updated = normalizeOne(q.match);
        if (updated !== q.match) {
          nextMatch = updated;
          changed = true;
        }
      }
    }
    if (Array.isArray(q.default_rules) && q.default_rules.length > 0) {
      let rulesChanged = false;
      const mappedRules = q.default_rules.map((rule) => {
        if (!rule) return rule;
        let ruleMatch = rule.match;
        let ruleValue = rule.value;
        let thisChanged = false;
        const parent = byId.get(rule.when);
        if (
          parent &&
          parent.type === "text" &&
          (parent.format ?? "text") === "date" &&
          !NO_MATCH_OPERATORS.has(rule.operator) &&
          typeof rule.match === "string"
        ) {
          const updated = normalizeOne(rule.match);
          if (updated !== rule.match) {
            ruleMatch = updated;
            thisChanged = true;
          }
        }
        if (
          q.type === "text" &&
          fmt === "date" &&
          !rule.value_today &&
          typeof rule.value === "string"
        ) {
          const updated = normalizeOne(rule.value);
          if (updated !== rule.value) {
            ruleValue = updated;
            thisChanged = true;
          }
        }
        if (!thisChanged) return rule;
        rulesChanged = true;
        return { ...rule, match: ruleMatch, value: ruleValue };
      });
      if (rulesChanged) {
        nextRules = mappedRules;
        changed = true;
      }
    }
    if (!changed) return q;
    return {
      ...q,
      default: nextDefault,
      match: nextMatch,
      ...(nextRules !== undefined ? { default_rules: nextRules } : {}),
    };
  });

  return { questions: nextQuestions, count };
}

export function visibilityMatches(question, parent, answers) {
  const val = answers[parent.id];
  if (parent.type === "check") {
    if (question.operator === "checked") return val === true;
    if (question.operator === "unchecked") return val !== true;
    return false;
  }
  const raw = typeof val === "string" ? val.trim() : "";
  if (question.operator === "answered") return raw.length > 0;
  if (parent.type === "text" && parent.format === "date") {
    const dk = parseDateKey(raw);
    if (!dk) return false;
    const matchRaw = String(question.match ?? "").trim();
    if (!matchRaw) return false;
    if (question.operator === "equals" || question.operator === "not_equals") {
      const mk = parseDateKey(matchRaw, { allowLegacy: true });
      if (!mk) return false;
      return question.operator === "equals" ? dk === mk : dk !== mk;
    }
    if (question.operator === "contains") {
      const mk = parseDateKey(matchRaw, { allowLegacy: true });
      const needle = mk ?? matchRaw.toLowerCase();
      return dk.includes(needle);
    }
    return false;
  }
  const t = raw.toLowerCase();
  const m = String(question.match ?? "").trim().toLowerCase();
  if (!t || !m) return false;
  if (question.operator === "equals") return t === m;
  if (question.operator === "not_equals") return t !== m;
  if (question.operator === "contains") return t.includes(m);
  return false;
}

export function ruleMatches(rule, parent, answers, todayISO) {
  const val = answers[parent.id];
  if (parent.type === "check") {
    if (rule.operator === "checked") return val === true;
    if (rule.operator === "unchecked") return val !== true;
    return false;
  }
  const raw = typeof val === "string" ? val.trim() : "";
  if (rule.operator === "answered") return raw.length > 0;
  if (parent.type === "text" && parent.format === "date") {
    const dk = parseDateKey(raw);
    if (!dk) return false;
    if (
      rule.operator === "is_today" ||
      rule.operator === "before_today" ||
      rule.operator === "after_today"
    ) {
      const tk = parseDateKey(todayISO);
      if (!tk) return false;
      if (rule.operator === "is_today") return dk === tk;
      if (rule.operator === "before_today") return dk < tk;
      return dk > tk;
    }
    const mk = parseDateKey(rule.match ?? "", { allowLegacy: true });
    if (!mk) return false;
    switch (rule.operator) {
      case "equals":
        return dk === mk;
      case "not_equals":
        return dk !== mk;
      case "before":
        return dk < mk;
      case "after":
        return dk > mk;
      case "on_or_before":
        return dk <= mk;
      case "on_or_after":
        return dk >= mk;
      default:
        return false;
    }
  }
  if (
    parent.type === "text" &&
    (parent.format === "number" || parent.format === "currency")
  ) {
    const nv = parseDecimal(raw, parent.format);
    const mv = parseDecimal(rule.match ?? "", parent.format);
    if (!nv || !mv) return false;
    const cmp = compareDecimals(nv, mv);
    switch (rule.operator) {
      case "equals":
        return cmp === 0;
      case "not_equals":
        return cmp !== 0;
      case "greater_than":
        return cmp > 0;
      case "less_than":
        return cmp < 0;
      case "at_least":
        return cmp >= 0;
      case "at_most":
        return cmp <= 0;
      default:
        return false;
    }
  }
  const t = raw.toLowerCase();
  const m = String(rule.match ?? "").trim().toLowerCase();
  if (!t || !m) return false;
  switch (rule.operator) {
    case "equals":
      return t === m;
    case "not_equals":
      return t !== m;
    case "contains":
      return t.includes(m);
    default:
      return false;
  }
}

function normalizeAnswerValue(q, rawValue) {
  if (q.type === "check") return rawValue === true;
  if (typeof rawValue !== "string") return "";
  if (q.type === "text" && q.format === "date") {
    const parsed = parseDateKey(rawValue);
    return parsed !== null ? parsed : rawValue;
  }
  return rawValue;
}

function resolveDefaultValue(q, plan, visibleSet, answers, today) {
  for (const rule of q.default_rules) {
    const parent = plan.byId.get(rule.when);
    if (
      parent &&
      visibleSet.has(parent.id) &&
      ruleMatches(rule, parent, answers, today)
    ) {
      if (q.type === "check") return rule.value === true;
      if (q.type === "text" && q.format === "date" && rule.value_today) {
        return today;
      }
      if (typeof rule.value === "string") {
        const s = rule.value.trim();
        if (!s) return "";
        if (q.type === "text" && q.format === "date") {
          return parseDateKey(s, { allowLegacy: true }) ?? s;
        }
        return s;
      }
      return "";
    }
  }
  if (q.type === "check") return q.default === true;
  if (q.type === "text" && q.format === "date" && q.default_today) {
    return today;
  }
  if (typeof q.default === "string" && q.default.trim()) {
    const s = q.default.trim();
    if (q.type === "text" && q.format === "date") {
      return parseDateKey(s, { allowLegacy: true }) ?? s;
    }
    return s;
  }
  return "";
}

export function formatReviewValue(q, value) {
  if (q.type === "check") return value === true;
  let out = typeof value === "string" ? value : "";
  if (q.type === "text" && q.format === "date" && out) {
    const parsed = parseDateKey(out, { allowLegacy: true });
    if (parsed !== null) out = toUSDate(parsed);
  }
  if (q.type === "text" && out && q.transform) {
    out = applyTextTransform(out, q.transform);
  }
  return out;
}

function evaluate(plan, baseAnswers, baseTouched, today, applyDefaults) {
  const visibleSet = new Set();
  const nextAnswers = {};
  const nextTouched = new Set();

  for (const id of plan.evalOrder) {
    const q = plan.byId.get(id);
    let isVisible = true;
    if (q.when) {
      const parent = plan.byId.get(q.when);
      isVisible =
        Boolean(parent) &&
        visibleSet.has(parent.id) &&
        visibilityMatches(q, parent, nextAnswers);
    }
    if (!isVisible) {
      continue;
    }
    visibleSet.add(id);
    const hasBase = Object.prototype.hasOwnProperty.call(baseAnswers, id);
    const isTouched = baseTouched.has(id);
    if (isTouched || !applyDefaults) {
      nextAnswers[id] = hasBase
        ? normalizeAnswerValue(q, baseAnswers[id])
        : q.type === "check"
          ? false
          : "";
      if (isTouched || !applyDefaults) {
        nextTouched.add(id);
      }
    } else {
      nextAnswers[id] = resolveDefaultValue(
        q,
        plan,
        visibleSet,
        nextAnswers,
        today,
      );
    }
  }

  const visible = [];
  const missing = [];
  const review = {};
  const orderedAnswers = {};

  for (const id of plan.authoredOrder) {
    if (!visibleSet.has(id)) continue;
    const q = plan.byId.get(id);
    const val = nextAnswers[id];
    visible.push(id);
    orderedAnswers[id] = val;
    review[id] = formatReviewValue(q, val);
    if (q.required) {
      if (q.type === "check") {
        if (val !== true) missing.push(id);
      } else if (typeof val !== "string" || !val.trim()) {
        missing.push(id);
      }
    }
  }

  return {
    answers: orderedAnswers,
    touched: nextTouched,
    today,
    visible,
    missing,
    review,
  };
}

export function initialize(plan, options = {}) {
  const mode = options.mode ?? "new";
  const todayRaw = options.today;
  const today =
    typeof todayRaw === "string" && todayRaw.trim()
      ? (parseDateKey(todayRaw) ?? todayRaw.trim())
      : localTodayISO();
  const inputAnswers =
    options.answers && typeof options.answers === "object"
      ? { ...options.answers }
      : {};
  const inputTouched = new Set(options.touched ?? []);

  if (mode === "resume") {
    for (const key of Object.keys(inputAnswers)) {
      inputTouched.add(key);
    }
    return evaluate(plan, inputAnswers, inputTouched, today, true);
  }
  if (mode === "snapshot") {
    return evaluate(plan, inputAnswers, inputTouched, today, false);
  }
  return evaluate(plan, inputAnswers, inputTouched, today, true);
}

export function edit(plan, state, questionId, value, options = {}) {
  const applyDefaults = options.applyDefaults ?? true;
  const baseAnswers = { ...(state.answers ?? {}), [questionId]: value };
  const baseTouched = new Set(state.touched ?? []);
  if (plan.byId.has(questionId)) {
    baseTouched.add(questionId);
  }
  const today =
    typeof state.today === "string" && state.today.trim()
      ? state.today
      : localTodayISO();
  return evaluate(plan, baseAnswers, baseTouched, today, applyDefaults);
}
