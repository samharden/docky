"""The revision is the only author-editable part of a project."""

import re
from datetime import date
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from .presets import default_preset, is_valid_preset, resolve_preset

FL = "3aa758df4959b85af544747d6511cb736c98dbc435903d062aa1505339862a93"
FRUIT = "13e4cbf4d1671659d9703660006c9e8cf8e90ef4f0d401b3019c07594f35ddf1"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


TextTransform = Literal["", "upper", "lower", "capitalize", "title"]

DefaultOperator = Literal[
    "checked",
    "unchecked",
    "answered",
    "equals",
    "not_equals",
    "contains",
    "before",
    "after",
    "on_or_before",
    "on_or_after",
    "is_today",
    "before_today",
    "after_today",
    "greater_than",
    "less_than",
    "at_least",
    "at_most",
]

_CHECK_RULE_OPS = frozenset({"checked", "unchecked"})
_TEXT_RULE_OPS = frozenset({"answered", "equals", "not_equals", "contains"})
_DATE_RULE_OPS = frozenset(
    {
        "answered",
        "equals",
        "not_equals",
        "before",
        "after",
        "on_or_before",
        "on_or_after",
        "is_today",
        "before_today",
        "after_today",
    }
)
_NUM_RULE_OPS = frozenset(
    {
        "answered",
        "equals",
        "not_equals",
        "greater_than",
        "less_than",
        "at_least",
        "at_most",
    }
)
_NO_MATCH_RULE_OPS = frozenset(
    {"checked", "unchecked", "answered", "is_today", "before_today", "after_today"}
)


class DefaultRule(Strict):
    when: str = Field(pattern=r"^q[a-z0-9_]{1,44}$")
    operator: DefaultOperator = "equals"
    match: str = Field(default="", max_length=200)
    value: str | bool = ""
    value_today: bool = False


class Question(Strict):
    id: str = Field(pattern=r"^q[a-z0-9_]{1,44}$")
    prompt: str = Field(min_length=1, max_length=200)
    group: str = Field(min_length=1, max_length=80)
    type: Literal["text", "check", "choice"]
    format: Literal["text", "date", "email", "phone", "number", "currency"] = "text"
    transform: TextTransform = ""
    preset: str = Field(default="", max_length=40)
    options: list[str] = Field(default_factory=list, max_length=400)
    required: bool = False
    when: str = ""
    operator: Literal[
        "checked", "unchecked", "equals", "not_equals", "answered", "contains"
    ] = "checked"
    match: str = Field(default="", max_length=200)
    default: str | bool = ""
    default_today: bool = False
    default_rules: list[DefaultRule] = Field(default_factory=list, max_length=20)
    review: bool = False


_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_US_DATE_RE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")
_LEGACY_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_LEGACY_US_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


def parse_date_key(value: str, *, allow_legacy: bool = False) -> str | None:
    if not isinstance(value, str):
        return None
    s = value.strip()
    iso_re = _LEGACY_ISO_DATE_RE if allow_legacy else _ISO_DATE_RE
    us_re = _LEGACY_US_DATE_RE if allow_legacy else _US_DATE_RE
    if m := iso_re.fullmatch(s):
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
    elif m := us_re.fullmatch(s):
        mo, d, y = int(m[1]), int(m[2]), int(m[3])
    else:
        return None
    try:
        dt = date(y, mo, d)
    except ValueError:
        return None
    return f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d}"


def format_date_us(iso_key: str) -> str:
    return f"{iso_key[5:7]}/{iso_key[8:10]}/{iso_key[0:4]}"


def static_default_key(q: Question):
    if q.type == "check":
        return ("check", q.default is True)
    if q.type == "text" and q.format == "date":
        if q.default_today:
            return ("date_today", "")
        if isinstance(q.default, str) and q.default.strip():
            return (
                "date",
                parse_date_key(q.default, allow_legacy=True) or q.default.strip(),
            )
        return ("date", "")
    return ("text", q.default.strip() if isinstance(q.default, str) else "")


def _allowed_rule_ops(parent: Question) -> frozenset[str]:
    if parent.type == "check":
        return _CHECK_RULE_OPS
    if parent.type == "text" and parent.format == "date":
        return _DATE_RULE_OPS
    if parent.type == "text" and parent.format in ("number", "currency"):
        return _NUM_RULE_OPS
    return _TEXT_RULE_OPS


def _check_default_value(
    q: Question,
    value: str | bool,
    value_today: bool,
    multiline: set[str],
    *,
    allow_empty_check: bool = True,
    allow_repairable_dates: bool = False,
):
    if value_today:
        if q.type != "text" or q.format != "date":
            raise ValueError("Only date fields can default to today’s date.")
        if value:
            raise ValueError(
                "Choose either today’s date or a fixed default date, not both."
            )
    if q.type == "check":
        if not isinstance(value, bool) and not (allow_empty_check and value == ""):
            raise ValueError("Checkbox defaults must be checked or unchecked.")
    else:
        if not isinstance(value, str):
            raise ValueError("Use a text value for this default.")
        if value:
            if len(value) > 1500 or any(
                ord(c) < 32 and not (c == "\n" and q.id in multiline) for c in value
            ):
                raise ValueError(
                    "Use up to 1,500 characters for a default value and only use line breaks in multiline answers."
                )
            if (
                q.type == "text"
                and q.format != "text"
                and not (allow_repairable_dates and q.format == "date")
            ):
                formatted(q, value.strip())


def question_options(q: Question) -> list[str]:
    if q.preset:
        return resolve_preset(q.preset)
    return list(q.options)


class Binding(Strict):
    question: str = ""
    reason: str = Field(default="", max_length=200)


class Spec(Strict):
    questions: list[Question] = Field(max_length=600)
    bindings: dict[str, Binding]
    role: Literal["", "petitioner"] = ""

    def check(self, info, allow_fault=False, *, allow_repairable_conditions=False):
        keys = {q.id: q for q in self.questions}
        if len(keys) != len(self.questions) or set(self.bindings) != {
            f["id"] for f in info["fields"]
        }:
            raise ValueError(
                "Each question needs a unique ID and each field needs a decision."
            )
        bound_types: dict[str, set[str]] = {}
        for f in info["fields"]:
            bq = self.bindings[f["id"]].question
            if bq:
                bound_types.setdefault(bq, set()).add(f.get("type", ""))
        multiline = multiline_questions(self, info)
        for q in self.questions:
            if q.type != "text" and q.format != "text":
                raise ValueError("Only text fields can have an input format.")
            if q.transform and q.type != "text":
                raise ValueError(
                    "Text transform is only available on text and dropdown fields."
                )
            _check_default_value(
                q,
                q.default,
                q.default_today,
                multiline,
                allow_repairable_dates=allow_repairable_conditions,
            )
            if q.preset or q.options:
                if q.type == "check":
                    raise ValueError("Checkboxes cannot have dropdown options.")
                if q.type == "choice" and q.id in bound_types:
                    raise ValueError("PDF choice groups keep their printed options.")
                if q.format != "text":
                    raise ValueError(
                        "Use plain text format with dropdown or multiple-choice options."
                    )
                if q.preset and q.options:
                    raise ValueError(
                        "Choose either a preset list or custom options, not both."
                    )
                if q.preset and not is_valid_preset(q.preset):
                    raise ValueError("Choose a valid built-in option list.")
                if q.options:
                    if len(q.options) < 2:
                        raise ValueError("Add at least two multiple-choice options.")
                    seen_opts = set()
                    for opt in q.options:
                        cleaned = opt.strip()
                        if (
                            not cleaned
                            or len(cleaned) > 200
                            or any(ord(c) < 32 for c in cleaned)
                        ):
                            raise ValueError(
                                "Each multiple-choice option must be 1–200 plain characters."
                            )
                        if cleaned.casefold() in seen_opts:
                            raise ValueError(
                                "Remove duplicate multiple-choice options."
                            )
                        seen_opts.add(cleaned.casefold())
            elif q.type == "choice" and q.id not in bound_types:
                raise ValueError(
                    "Standalone multiple-choice questions need a preset or at least two options."
                )
            if q.when:
                parent = keys.get(q.when)
                if parent is None or (q.operator in ("checked", "unchecked")) != (
                    parent.type == "check"
                ):
                    raise ValueError(
                        "Choose a valid controlling question and comparison."
                    )
                if (
                    q.operator not in ("checked", "unchecked", "answered")
                    and not q.match.strip()
                ):
                    raise ValueError("Enter the answer to compare.")
            for rule in q.default_rules:
                parent = keys.get(rule.when)
                if parent is None or parent.id == q.id:
                    raise ValueError(
                        "Choose another question for each conditional default rule."
                    )
                if rule.operator not in _allowed_rule_ops(parent):
                    raise ValueError(
                        f"Choose a valid comparison for {parent.prompt} in {q.prompt}."
                    )
                if rule.operator not in _NO_MATCH_RULE_OPS:
                    if not rule.match.strip():
                        raise ValueError(
                            f"Enter a comparison value for {q.prompt}."
                        )
                    if (
                        parent.type == "text"
                        and parent.format in ("date", "number", "currency")
                        and not (
                            allow_repairable_conditions and parent.format == "date"
                        )
                    ):
                        formatted(parent, rule.match.strip())
                _check_default_value(
                    q,
                    rule.value,
                    rule.value_today,
                    multiline,
                    allow_empty_check=False,
                    allow_repairable_dates=allow_repairable_conditions,
                )
        visit_state: dict[str, int] = {}

        def visit(qid: str):
            st = visit_state.get(qid, 0)
            if st == 1:
                raise ValueError("A question cannot depend on itself, even indirectly.")
            if st == 2:
                return
            visit_state[qid] = 1
            cur = keys[qid]
            deps = dict.fromkeys(
                ([cur.when] if cur.when else [])
                + [r.when for r in cur.default_rules]
            )
            for dep in deps:
                if dep in keys:
                    visit(dep)
            visit_state[qid] = 2

        for q in self.questions:
            visit(q.id)
        choices = {}
        for f in info["fields"]:
            b = self.bindings[f["id"]]
            if b.question and f["type"] == "choice":
                options = set(f["options"])
                if choices.setdefault(b.question, options) != options:
                    raise ValueError("Linked choices must offer the same options.")
            if (
                b.question == "prior"
                and allow_fault
                and f["name"] == "Petitioner printed name"
            ):
                continue
            if b.question and (
                b.question not in keys or keys[b.question].type != f["type"] or b.reason
            ):
                raise ValueError("Choose a compatible question or a blank reason.")
        for q in self.questions:
            allowed = choices.get(q.id) or question_options(q)
            if isinstance(q.default, str) and q.default and allowed and q.default not in allowed:
                raise ValueError(f"Choose an available default option for {q.prompt}")
            for rule in q.default_rules:
                if (
                    isinstance(rule.value, str)
                    and rule.value
                    and allowed
                    and rule.value not in allowed
                ):
                    raise ValueError(
                        f"Choose an available default option for {q.prompt}"
                    )
        if not allow_repairable_conditions and (problem := self.condition_problem(info)):
            raise ValueError(problem)
        used = (
            {b.question for b in self.bindings.values()}
            | {q.when for q in self.questions}
            | {r.when for q in self.questions for r in q.default_rules}
            | {
                q.id
                for q in self.questions
                if q.type == "choice" and (q.options or q.preset)
            }
        )
        if any(q.id not in used for q in self.questions):
            raise ValueError("Remove questions without destinations.")

    def condition_problem(self, info):
        # Also check saved revisions created before comparison validation.
        keys = {q.id: q for q in self.questions}
        choices = {
            self.bindings[f["id"]].question: f["options"]
            for f in info["fields"]
            if f["type"] == "choice"
        }
        for q in self.questions:
            if (
                q.type == "text"
                and q.format == "date"
                and not q.default_today
                and isinstance(q.default, str)
                and q.default.strip()
                and parse_date_key(q.default) is None
            ):
                return (
                    f'“{q.prompt}” has an invalid or legacy default date “{q.default}”. '
                    "Use a valid date (MM/DD/YYYY or YYYY-MM-DD) in Map fields."
                )
            if (
                q.when
                and q.when in keys
                and q.operator in ("equals", "not_equals")
                and keys[q.when].type == "text"
                and keys[q.when].format == "date"
                and parse_date_key(q.match) is None
            ):
                parent = keys[q.when]
                return (
                    f'“{q.prompt}” compares “{parent.prompt}” with an invalid date “{q.match}”. '
                    "Use a valid date (MM/DD/YYYY or YYYY-MM-DD) in Map fields."
                )
            for rule in q.default_rules:
                if (
                    rule.when in keys
                    and keys[rule.when].type == "text"
                    and keys[rule.when].format == "date"
                    and rule.operator
                    in (
                        "equals",
                        "not_equals",
                        "before",
                        "after",
                        "on_or_before",
                        "on_or_after",
                    )
                    and parse_date_key(rule.match) is None
                ):
                    parent = keys[rule.when]
                    return (
                        f'“{q.prompt}” compares “{parent.prompt}” with an invalid date “{rule.match}”. '
                        "Use a valid date (MM/DD/YYYY or YYYY-MM-DD) in Map fields."
                    )
                if (
                    q.type == "text"
                    and q.format == "date"
                    and not rule.value_today
                    and isinstance(rule.value, str)
                    and rule.value.strip()
                    and parse_date_key(rule.value) is None
                ):
                    return (
                        f'“{q.prompt}” sets an invalid or legacy default date “{rule.value}”. '
                        "Use a valid date (MM/DD/YYYY or YYYY-MM-DD) in Map fields."
                    )
            checks = []
            if q.when and q.operator in ("equals", "not_equals", "contains"):
                checks.append((q.when, q.operator, q.match))
            for rule in q.default_rules:
                if rule.operator in ("equals", "not_equals", "contains"):
                    checks.append((rule.when, rule.operator, rule.match))
            for when_id, op, raw_match in checks:
                parent = keys[when_id]
                allowed = choices.get(parent.id) or question_options(parent)
                if allowed:
                    match = raw_match.strip().lower()
                    if not any(
                        match in option.strip().lower()
                        if op == "contains"
                        else match == option.strip().lower()
                        for option in allowed
                    ):
                        return (
                            f'“{q.prompt}” still compares “{parent.prompt}” with “{raw_match}”. '
                            "Update that condition before removing or renaming the option."
                        )
        return None

    def blockers(self, info):
        reasons = []
        if problem := self.condition_problem(info):
            reasons.append(problem)
        if info["hash"] == FL and self.role != "petitioner":
            reasons.append("Confirm the petitioner role in the mapper.")
        if any(b.question == "prior" for b in self.bindings.values()):
            reasons.append("Repair the test-only binding.")
        if any(not b.question and not b.reason for b in self.bindings.values()):
            reasons.append("Resolve all unassigned fields.")
        if any(q.review for q in self.questions):
            reasons.append("Review flagged questions.")
        if not info["fields"]:
            reasons.append("No fillable fields.")
        return reasons


def propose(info):
    florida = info["hash"] == FL
    jurisdiction = info.get("jurisdiction") or ("FL" if florida else "")
    questions, bindings = {}, {}
    for i, f in enumerate(info["fields"]):
        key = f"q{i}"
        group = "Document details" if info.get("word") else f"Page {f['page']}"
        prompt = f["label"]
        review = bool(
            re.search(
                r"name|party|attorney|client|signature|person|respondent|petitioner",
                prompt,
                re.IGNORECASE,
            )
        )
        when = ""
        if f["type"] == "unsupported":
            bindings[f["id"]] = Binding(
                reason="Reserved for manual signature." if f.get("signature") else ""
            )
            continue
        if florida:
            group = (
                "Case details"
                if i < 6
                else "Petitioner"
                if i < 17
                else "Delivery"
                if i < 22
                else "Other party"
                if i < 28
                else "Signature block"
                if i < 34
                else "Nonlawyer assistance"
            )
            review = False  # Separate explicit role gate applies to this exact hash.
            if i in (4, 6, 28):
                key, prompt, group = "q4", "Petitioner’s full legal name", "Petitioner"
            if i in (14, 33):
                key, prompt = "q14", "Primary email address"
            if i == 21:
                prompt = "Service date (MM/DD/YYYY)"
            if i == 34:
                questions["qhelp"] = Question(
                    id="qhelp",
                    prompt="Did a nonlawyer help?",
                    group=group,
                    type="check",
                )
            if i >= 34:
                when = "qhelp"
            if i == 35:
                bindings[f["id"]] = Binding(
                    reason="Petitioner-only scenario. Leave respondent unselected."
                )
                continue
            if i == 38:
                prompt = "Street of nonlawyer"
        preset = (
            default_preset(prompt, jurisdiction)
            or default_preset(f["label"], jurisdiction)
            if f["type"] == "text" and not f.get("rows")
            else ""
        )
        questions.setdefault(
            key,
            Question(
                id=key,
                prompt=prompt,
                group=group,
                type=f["type"],
                preset=preset,
                required=bool(info.get("word")) or (florida and key == "q4"),
                when=when,
                review=(review and not info.get("word")) or f.get("review", False),
            ),
        )
        bindings[f["id"]] = Binding(question=key)
    if florida:
        questions = {k: questions[k] for k in dict.fromkeys(["q4", "q14", *questions])}
    return Spec(questions=list(questions.values()), bindings=bindings)


def formatted(q, value):
    if q.format == "date":
        key = parse_date_key(value)
        if key is None:
            raise ValueError(f"Use a valid date (MM/DD/YYYY) for {q.prompt}")
        return format_date_us(key)
    patterns = {
        "email": r"[^\s@]+@[^\s@]+",
        "phone": r"(?=.*\d)[\d+() .#-]+(?:\s*(?:ext\.?|x)\s*\d+)?",
        "number": r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)",
        "currency": r"-?\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?",
    }
    if q.format in patterns and not re.fullmatch(
        patterns[q.format], value, re.IGNORECASE
    ):
        raise ValueError(f"Check the {q.format} entry for {q.prompt}")
    return value


def multiline_questions(spec, info):
    ordinary = {
        spec.bindings[f["id"]].question for f in info["fields"] if not f.get("rows")
    }
    return {
        q.id
        for q in spec.questions
        if q.type == "text" and q.format == "text" and q.id not in ordinary
    }


def _visibility_matches(q: Question, parent: Question, answers) -> bool:
    value = answers.get(parent.id)
    if parent.type == "check":
        if q.operator == "checked":
            return value is True
        if q.operator == "unchecked":
            return value is False or value is None
        return False
    raw = value.strip() if isinstance(value, str) else ""
    if q.operator == "answered":
        return bool(raw)
    if parent.type == "text" and parent.format == "date":
        dk = parse_date_key(raw)
        if dk is None:
            return False
        match_raw = q.match.strip()
        if not match_raw:
            return False
        if q.operator in ("equals", "not_equals"):
            mk = parse_date_key(match_raw, allow_legacy=True)
            if mk is None:
                return False
            return dk == mk if q.operator == "equals" else dk != mk
        if q.operator == "contains":
            mk = parse_date_key(match_raw, allow_legacy=True)
            needle = mk if mk is not None else match_raw.lower()
            return needle in dk
        return False
    text = raw.lower()
    match = q.match.strip().lower()
    if not text or not match:
        return False
    if q.operator == "equals":
        return text == match
    if q.operator == "not_equals":
        return text != match
    if q.operator == "contains":
        return match in text
    return False


def visible_ids(spec, answers):
    by_id = {q.id: q for q in spec.questions}
    shown: dict[str, bool] = {}

    def visible(q: Question) -> bool:
        if q.id in shown:
            return shown[q.id]
        shown[q.id] = False
        if not q.when:
            ok = True
        else:
            parent = by_id.get(q.when)
            ok = (
                parent is not None
                and visible(parent)
                and _visibility_matches(q, parent, answers)
            )
        shown[q.id] = ok
        return ok

    return {q.id for q in spec.questions if visible(q)}


def apply_text_transform(value: str, transform: str) -> str:
    if not value or not transform:
        return value
    if transform == "upper":
        return value.upper()
    if transform == "lower":
        return value.lower()
    if transform == "capitalize":
        for i, ch in enumerate(value):
            if ch.isalpha():
                return value[:i] + ch.upper() + value[i + 1 :]
        return value
    if transform == "title":
        return re.sub(
            r"[^\W\d_](?:[^\W\d_]|['’])*",
            lambda m: m.group(0)[0].upper() + m.group(0)[1:].lower(),
            value,
        )
    return value


def resolve(spec, answers, test=False, *, partial=False, info=None):
    multiline = multiline_questions(spec, info) if info else set()
    values = {}
    active = visible_ids(spec, answers)
    for q in spec.questions:
        value = answers.get(q.id, False if q.type == "check" else "")
        if q.id not in active:
            continue
        if q.type == "check":
            if type(value) != bool:
                raise ValueError("A checkbox requires yes or no.")
        elif (
            not isinstance(value, str)
            or len(value) > 1500
            or any(ord(c) < 32 and not (c == "\n" and q.id in multiline) for c in value)
        ):
            raise ValueError(
                "Use up to 1,500 characters and only use line breaks in multiline answers."
            )
        if (
            not partial
            and q.required
            and not (value.strip() if isinstance(value, str) else value)
        ):
            raise ValueError(f"Required — {q.prompt}")
        if q.type == "text" and q.format != "text" and value.strip():
            try:
                value = formatted(q, value.strip())
            except ValueError:
                if not partial:
                    raise
        opts = question_options(q)
        if not opts and info and q.type == "choice":
            for f in info["fields"]:
                if spec.bindings[f["id"]].question == q.id and f.get("options"):
                    opts = list(f["options"])
                    break
        if opts and value and value not in opts and not partial:
            raise ValueError(f"Choose an available option for {q.prompt}")
        if q.type == "text" and isinstance(value, str) and value and q.transform:
            value = apply_text_transform(value, q.transform)
        values[q.id] = value
    if test:
        values["prior"] = "Taylor Prior"
    return {fid: values.get(b.question, "") for fid, b in spec.bindings.items()}


def placement_order(item):
    return item["page"], round(item["box"][1] * 100), item["box"][0]


def placed_spec(info, items, previous=None, original_labels=None):
    """Carry interview decisions by old field identity, even when page order changes."""
    proposed = propose(info)
    prior = previous or Spec(questions=[], bindings={})
    questions = {q.id: q for q in prior.questions}
    variants = {}
    bindings = {}
    additions = []
    origins = set()
    renamed = {}
    defaults = {q.id: q for q in proposed.questions}
    for item, field in zip(
        sorted(items, key=placement_order), info["fields"], strict=True
    ):
        fid = field["id"]
        origin = item.get("origin")
        if origin and (origin not in prior.bindings or origin in origins):
            raise ValueError(
                "A placement references a missing or duplicate original field."
            )
        kind = item["type"]
        fmt = "text" if kind == "check" else kind
        if origin:
            origins.add(origin)
            binding = prior.bindings[origin]
            if not binding.question:
                bindings[fid] = binding
                continue
            question = questions[binding.question]
            by_type = variants.setdefault(question.id, {})
            if kind not in by_type:
                # Split linked destinations only where their input types diverge.
                same = kind == (
                    "check" if question.type == "check" else question.format
                )
                clear_choices = field["type"] != "text" or fmt != "text"
                by_type[kind] = question.model_copy(
                    update={
                        "id": question.id if same else "q_" + uuid4().hex,
                        "type": field["type"],
                        "format": fmt,
                        **({"preset": "", "options": []} if clear_choices else {}),
                        **({"transform": ""} if field["type"] != "text" else {}),
                        **({"default": "", "default_today": False, "default_rules": []} if not same else {}),
                        "review": question.review or (not same and bool(by_type)),
                    }
                )
            q = by_type[kind]
            if (
                original_labels
                and original_labels[origin] == question.prompt
                and item["label"] != question.prompt
            ):
                renamed[q.id] = item["label"]
        else:
            q = defaults[proposed.bindings[fid].question]
            q.format = fmt
            if fmt != "text":
                q.preset = ""
                q.options = []
            if previous:
                q.id = "q_" + uuid4().hex
            additions.append(q)
        bindings[fid] = Binding(question=q.id)
    retained = []
    for old in prior.questions:
        # Interview-only choices are authored questions even without dependents.
        if old.type == "choice" and (old.preset or old.options):
            variants[old.id] = {old.type: old}
        options = list(variants.get(old.id, {}).values())
        if len(options) > 1:
            for option in options:
                if option.id != old.id:
                    option.review = True
        for option in options:
            if (
                option.id in renamed
                and sum(b.question == option.id for b in bindings.values()) == 1
            ):
                option.prompt = renamed[option.id]
        retained.extend(options)
    # Interview-only screens have no placement. Preserve their position and
    # any parent screens when fields move, but drop unused checkbox screens.
    active = {q.id for q in retained}
    queue = [q for q in retained]
    while queue:
        child = queue.pop()
        parents = ([child.when] if child.when else []) + [
            r.when for r in child.default_rules
        ]
        for parent in parents:
            if not parent or parent in active:
                continue
            old = questions[parent]
            if any(b.question == old.id for b in prior.bindings.values()):
                kind_label = "checkbox" if old.type == "check" else "field"
                raise ValueError(
                    f"Keep a {kind_label} for “{old.prompt}” or remove its conditional rules in Map fields first."
                )
            variants[old.id] = {old.type: old}
            active.add(old.id)
            queue.append(old)
    retained = [q for old in prior.questions for q in variants.get(old.id, {}).values()]
    return Spec(questions=retained + additions, bindings=bindings, role=prior.role)


class WordAuthorMeta(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    renames: dict[str, str] = Field(default_factory=dict, max_length=200)
    questions: list[Question] | None = Field(default=None, max_length=600)
    fieldMap: dict[str, Binding] | None = Field(default=None, max_length=200)


def reconcile_word_spec(
    info,
    meta: WordAuthorMeta | None = None,
    previous_info=None,
    previous_spec: Spec | None = None,
):
    """Derive bindings from the worker-inspected DOCX while preserving field identity."""
    if not info.get("word") or not info.get("fields"):
        raise ValueError("Add at least one field such as {{ first_name }}.")
    inspected_names = {f["name"] for f in info["fields"]}
    if meta and meta.questions is not None:
        if meta.fieldMap is None:
            raise ValueError("Missing field mappings for Word document.")
        extra_keys = set(meta.fieldMap) - inspected_names
        if extra_keys:
            raise ValueError("Field mappings did not match the placeholders in the document.")
        bindings = {}
        for f in info["fields"]:
            binding = meta.fieldMap.get(f["name"])
            if binding is None:
                raise ValueError(f"Missing mapping for placeholder {f['name']}.")
            bindings[f["id"]] = binding
        role = previous_spec.role if previous_spec else ""
        return Spec(questions=meta.questions, bindings=bindings, role=role)

    if previous_spec is None or previous_info is None:
        return propose(info)

    renames = meta.renames if meta else {}
    old_by_id = {f["id"]: f for f in previous_info["fields"]}
    old_by_name = {f["name"]: f for f in previous_info["fields"]}
    seen_origins = set()
    for new_name, old_fid in renames.items():
        if old_fid not in old_by_id:
            raise ValueError("A placeholder rename references a missing original field.")
        if old_fid in seen_origins:
            raise ValueError("Two placeholders cannot rename from the same original field.")
        if new_name not in inspected_names:
            raise ValueError("A placeholder rename did not match the revised document.")
        seen_origins.add(old_fid)

    proposed = propose(info)
    proposed_q = {q.id: q for q in proposed.questions}
    old_questions = {q.id: q for q in previous_spec.questions}
    bindings = {}
    additions = []
    used_q_ids = {q.id for q in previous_spec.questions}

    for f in info["fields"]:
        fid = f["id"]
        name = f["name"]
        origin_id = renames.get(name)
        if origin_id is None:
            cand = old_by_name.get(name)
            if cand and cand["id"] not in seen_origins:
                origin_id = cand["id"]
        if origin_id is not None:
            bindings[fid] = previous_spec.bindings[origin_id].model_copy()
        else:
            q = proposed_q[proposed.bindings[fid].question].model_copy()
            if q.id in used_q_ids:
                q.id = "q_" + uuid4().hex
            used_q_ids.add(q.id)
            additions.append(q)
            bindings[fid] = Binding(question=q.id)

    bound_q_ids = {b.question for b in bindings.values() if b.question}
    retained_ids = set(bound_q_ids)
    for q in previous_spec.questions:
        if q.type == "choice" and (q.preset or q.options):
            retained_ids.add(q.id)

    # Protect controllers of retained questions; refuse to silently drop a bound controller.
    changed = True
    while changed:
        changed = False
        for q in previous_spec.questions:
            if q.id not in retained_ids:
                continue
            parents = ([q.when] if q.when else []) + [r.when for r in q.default_rules]
            for parent_id in parents:
                if not parent_id or parent_id in retained_ids:
                    continue
                parent = old_questions.get(parent_id)
                if parent is None:
                    continue
                was_bound = any(
                    b.question == parent.id for b in previous_spec.bindings.values()
                )
                if was_bound and parent.id not in bound_q_ids:
                    raise ValueError(
                        f"Keep a placeholder for “{parent.prompt}” or update its conditional rules first."
                    )
                retained_ids.add(parent.id)
                changed = True

    retained = [q.model_copy() for q in previous_spec.questions if q.id in retained_ids]
    return Spec(
        questions=retained + additions,
        bindings=bindings,
        role=previous_spec.role,
    )
