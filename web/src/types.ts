import {
  MAX_DEFAULT_RULES,
  MAX_QUESTIONS,
  NO_MATCH_OPERATORS,
  OPERATOR_LABELS,
  TEXT_TRANSFORM_LABELS,
  applyTextTransform,
  compile,
  edit,
  findDateIssues,
  formatReviewValue,
  initialize,
  localTodayISO,
  normalizeLegacyDates,
  parseDateKey,
  parseDecimal,
  ruleMatches,
  ruleOperatorsFor,
  toISODate,
  toUSDate,
  validateRules,
  visibilityMatches,
  visibilityOperatorsFor,
  type Answers,
  type DateIssue,
  type DefaultOperator,
  type DefaultRule,
  type EditOptions,
  type Format,
  type InitializeMode,
  type InitializeOptions,
  type Plan,
  type Result,
  type RuleQuestion,
  type State,
  type TextTransform,
  type Value,
  type VisibilityOperator,
} from "../../studio/portal/rules.mjs";

export {
  MAX_DEFAULT_RULES,
  MAX_QUESTIONS,
  NO_MATCH_OPERATORS,
  OPERATOR_LABELS,
  TEXT_TRANSFORM_LABELS,
  applyTextTransform,
  compile,
  edit,
  findDateIssues,
  formatReviewValue,
  initialize,
  localTodayISO,
  normalizeLegacyDates,
  parseDateKey,
  parseDecimal,
  ruleMatches,
  ruleOperatorsFor,
  toISODate,
  toUSDate,
  validateRules,
  visibilityMatches,
  visibilityOperatorsFor,
  type Answers,
  type DateIssue,
  type DefaultOperator,
  type DefaultRule,
  type EditOptions,
  type Format,
  type InitializeMode,
  type InitializeOptions,
  type Plan,
  type Result,
  type RuleQuestion,
  type State,
  type TextTransform,
  type Value,
  type VisibilityOperator,
};

export type Question = {
  id: string;
  prompt: string;
  format: Format;
  transform?: TextTransform;
  type: "text" | "check" | "choice";
  preset?: string;
  options?: string[];
  group: string;
  required: boolean;
  when: string;
  operator?: VisibilityOperator;
  match?: string;
  default?: string | boolean;
  default_today?: boolean;
  default_rules?: DefaultRule[];
  review: boolean;
};
export type Binding = { question: string; reason?: string };
export type Spec = {
  questions: Question[];
  bindings: Record<string, Binding>;
  role: string;
};
export type Field = {
  id: string;
  name: string;
  label: string;
  type: string;
  page: number;
  box: number[];
  rows?: number[][];
  near: string;
  exports: string[];
  options?: Record<string, string>;
  locations?: { page: number; box: number[]; option?: string }[];
  option?: string;
  locationId?: string;
};
export type Scenario = { name: string; answers: Answers; expected?: Answers };
export type Output = {
  pdf: string;
  stored: Answers;
  issues: {
    id: string;
    field: string;
    page: number;
    question: string;
    actual: string | boolean;
    expected: string | boolean;
    reason: string;
    suggestion: string;
  }[];
};
export type Report = {
  passed: boolean;
  revision: number;
  cases: (Scenario & Output)[];
};
export type Placement = {
  origin?: string;
  lines?: number[][];
  page: number;
  type: Format | "check";
  box: number[];
  label: string;
};
export type Part = { name: string; start: number; end: number };
export type WordPreviewRun = {
  text?: string;
  field?: string;
  bold?: boolean;
  italic?: boolean;
  underline?: boolean;
  font?: string;
  size?: number;
};
export type WordPreviewBlock = {
  kind?: "paragraph" | "heading1" | "heading2";
  align?: "left" | "center" | "right";
  list?: "bullet" | "number";
  indentLeft?: number;
  indentRight?: number;
  firstLineIndent?: number;
  runs: WordPreviewRun[];
};
export type WordEditIntent = "original" | "simplified-copy";
export type HistoryEntry = {
  rev: number;
  created: string;
  reviewer: string | null;
  approved?: string | null;
  current?: boolean;
  status?: "current" | "restorable" | "copy-only" | "unavailable";
  reason?: string;
  sourceChanged?: boolean;
  downloadable?: boolean;
};
export type Project = {
  word?: boolean;
  wordText?: string;
  wordBlocks?: WordPreviewBlock[];
  wordLayout?: { left?: number; right?: number; font?: string };
  wordEditable?: boolean;
  wordEditReasons?: string[];
  canSaveInPlace?: boolean;
  saveInPlaceReason?: string;
  parts?: Part[];
  jurisdiction?: string;
  flatSource?: string | null;
  layout: Placement[];
  workspace: string;
  document: string;
  documentName: string;
  interviewName: string;
  id: string;
  name: string;
  revision: number;
  hash: string;
  fields: Field[];
  pages: number[];
  spec: Spec;
  florida: boolean;
  custom: boolean;
  scenarios: Scenario[];
  blockers: string[];
  report: Report | null;
  reviewer: string;
  approved: string;
  history: HistoryEntry[];
};
export type Summary = {
  words?: number;
  id: string;
  name: string;
  documents: number;
  interviews: number;
  approved: number;
  created: string;
};
export type DocumentEntry = {
  word?: boolean;
  packet?: boolean;
  id: string;
  name: string;
  pages: number;
  fields: number;
  interviews: {
    id: string;
    name: string;
    rev: number;
    approved: string | null;
  }[];
};
export type Workspace = {
  id: string;
  name: string;
  documents: DocumentEntry[];
};
export type InterviewSession = {
  revision: number;
  answers: Answers;
  touched?: string[];
  today?: string;
  tab: number;
  page: number;
  review: boolean;
  result?: Output;
};
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}
export async function api<T>(
  url: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const form = body instanceof FormData;
  const r = await fetch(
    "/api/" + url,
    body
      ? {
          signal,
          method: "POST",
          headers: {
            "X-Docky": "local",
            ...(form ? {} : { "Content-Type": "application/json" }),
          },
          body: form ? body : JSON.stringify(body),
        }
      : signal
        ? { signal }
        : {},
  );
  if (r.status === 401) window.dispatchEvent(new Event("docky:expired"));
  if (!r.ok) {
    const error = await r.json().catch(() => ({}));
    throw new ApiError(
      r.status,
      typeof error.detail === "string"
        ? error.detail
        : "Could not complete that action. Check your entries and try again.",
    );
  }
  return r.json();
}
export function show(v: string | boolean) {
  return typeof v === "boolean" ? (v ? "Checked" : "Unchecked") : v || "Blank";
}

export function locations(f: Field): Field[] {
  return (f.rows?.map((box) => ({ box })) ?? f.locations ?? [f]).map(
    (spot, i) => ({
      ...f,
      ...spot,
      locationId: f.id + "-" + i,
    }),
  );
}

export function rowsOf(field: Placement) {
  return [field.box, ...(field.lines ?? [])];
}
export function intersects(first: Placement, second: Placement) {
  return (
    first.page === second.page &&
    rowsOf(first).some(([x, y, w, h]) =>
      rowsOf(second).some(
        ([a, b, c, d]) =>
          Math.min(x + w, a + c) > Math.max(x, a) &&
          Math.min(y + h, b + d) > Math.max(y, b),
      ),
    )
  );
}
