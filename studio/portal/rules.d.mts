export type Format =
  | "text"
  | "email"
  | "date"
  | "number"
  | "currency"
  | "phone";

export type TextTransform = "" | "upper" | "lower" | "capitalize" | "title";

export type VisibilityOperator =
  | "checked"
  | "unchecked"
  | "answered"
  | "equals"
  | "not_equals"
  | "contains";

export type DefaultOperator =
  | VisibilityOperator
  | "before"
  | "after"
  | "on_or_before"
  | "on_or_after"
  | "is_today"
  | "before_today"
  | "after_today"
  | "greater_than"
  | "less_than"
  | "at_least"
  | "at_most";

export type DefaultRule = {
  when: string;
  operator: DefaultOperator;
  match: string;
  value: string | boolean;
  value_today?: boolean;
};

export type RuleQuestion = {
  id: string;
  prompt?: string;
  group?: string;
  type: "text" | "check" | "choice";
  format?: Format;
  transform?: TextTransform;
  preset?: string;
  options?: string[];
  required?: boolean;
  when?: string;
  operator?: VisibilityOperator;
  match?: string;
  default?: string | boolean;
  default_today?: boolean;
  default_rules?: DefaultRule[];
};

export type Value = string | boolean;
export type Answers = Record<string, Value>;

export type State = {
  answers: Answers;
  touched: Set<string>;
  today: string;
};

export type Result = State & {
  visible: string[];
  missing: string[];
  review: Answers;
};

export type Plan = Readonly<{
  questions: readonly Readonly<RuleQuestion>[];
  byId: ReadonlyMap<string, Readonly<RuleQuestion>>;
  authoredOrder: readonly string[];
  evalOrder: readonly string[];
}>;

export type InitializeMode = "new" | "resume" | "snapshot";

export type InitializeOptions = {
  mode?: InitializeMode;
  answers?: Answers;
  touched?: Iterable<string>;
  today?: string;
};

export type EditOptions = {
  applyDefaults?: boolean;
};

export const MAX_QUESTIONS: number;
export const MAX_DEFAULT_RULES: number;
export const TEXT_TRANSFORM_LABELS: Readonly<Record<TextTransform, string>>;
export const NO_MATCH_OPERATORS: ReadonlySet<DefaultOperator>;
export const OPERATOR_LABELS: Readonly<Record<DefaultOperator, string>>;

export function localTodayISO(now?: Date): string;
export interface DateParseOptions {
  allowLegacy?: boolean;
}
export function parseDateKey(value: string, options?: DateParseOptions): string | null;
export function toISODate(value: string, options?: DateParseOptions): string;
export function toUSDate(value: string, options?: DateParseOptions): string;
export function parseDecimal(
  value: string,
  format?: "number" | "currency",
): { neg: boolean; intPart: string; fracPart: string } | null;
export function applyTextTransform(
  value: string,
  transform?: TextTransform,
): string;
export function visibilityOperatorsFor(
  parent: Pick<RuleQuestion, "type" | "format"> | undefined,
): { value: VisibilityOperator; label: string }[];
export function ruleOperatorsFor(
  parent: Pick<RuleQuestion, "type" | "format"> | undefined,
): { value: DefaultOperator; label: string }[];
export function compile(questions: readonly RuleQuestion[]): Plan;
export interface DateIssue {
  questionId: string;
  questionPrompt: string;
  location: "default" | "visibility" | "rule_match" | "rule_value";
  ruleIndex?: number;
  raw: string;
  normalized: string | null;
}

export function validateRules(questions: readonly RuleQuestion[]): string | null;
export function findDateIssues(questions: readonly RuleQuestion[]): DateIssue[];
export function normalizeLegacyDates<T extends RuleQuestion>(
  questions: readonly T[],
): { questions: T[]; count: number };
export function visibilityMatches(
  question: Readonly<RuleQuestion>,
  parent: Readonly<RuleQuestion>,
  answers: Answers,
): boolean;
export function ruleMatches(
  rule: Readonly<DefaultRule>,
  parent: Readonly<RuleQuestion>,
  answers: Answers,
  todayISO: string,
): boolean;
export function formatReviewValue(
  question: Pick<RuleQuestion, "type" | "format" | "transform">,
  value: Value,
): Value;
export function initialize(plan: Plan, options?: InitializeOptions): Result;
export function edit(
  plan: Plan,
  state: State,
  questionId: string,
  value: Value,
  options?: EditOptions,
): Result;
