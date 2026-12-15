"""The revision is the only author-editable part of a project."""

import re
from datetime import datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from .presets import default_preset, is_valid_preset, resolve_preset

FL = "3aa758df4959b85af544747d6511cb736c98dbc435903d062aa1505339862a93"
FRUIT = "13e4cbf4d1671659d9703660006c9e8cf8e90ef4f0d401b3019c07594f35ddf1"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Question(Strict):
    id: str = Field(pattern=r"^q[a-z0-9_]{1,44}$")
    prompt: str = Field(min_length=1, max_length=200)
    group: str = Field(min_length=1, max_length=80)
    type: Literal["text", "check", "choice"]
    format: Literal["text", "date", "email", "phone", "number", "currency"] = "text"
    preset: str = Field(default="", max_length=40)
    options: list[str] = Field(default_factory=list, max_length=400)
    required: bool = False
    when: str = ""
    operator: Literal[
        "checked", "unchecked", "equals", "not_equals", "answered", "contains"
    ] = "checked"
    match: str = Field(default="", max_length=200)
    review: bool = False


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

    def check(self, info, allow_fault=False):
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
        for q in self.questions:
            if q.type != "text" and q.format != "text":
                raise ValueError("Only text fields can have an input format.")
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
                seen = {q.id}
                while parent:
                    if parent.id in seen:
                        raise ValueError(
                            "A question cannot depend on itself, even indirectly."
                        )
                    seen.add(parent.id)
                    parent = keys.get(parent.when)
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
        used = (
            {b.question for b in self.bindings.values()}
            | {q.when for q in self.questions}
            | {
                q.id
                for q in self.questions
                if q.type == "choice" and (q.options or q.preset)
            }
        )
        if any(q.id not in used for q in self.questions):
            raise ValueError("Remove questions without destinations.")

    def blockers(self, info):
        reasons = []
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
        group = f"Page {f['page']}"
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
                required=florida and key == "q4",
                when=when,
                review=review or f.get("review", False),
            ),
        )
        bindings[f["id"]] = Binding(question=key)
    if florida:
        questions = {k: questions[k] for k in dict.fromkeys(["q4", "q14", *questions])}
    return Spec(questions=list(questions.values()), bindings=bindings)


def formatted(q, value):
    if q.format == "date":
        for pattern in ("%Y-%m-%d", "%m/%d/%Y"):
            try:
                return datetime.strptime(value, pattern).strftime("%m/%d/%Y")
            except ValueError:
                pass
        raise ValueError(f"Use a valid date (MM/DD/YYYY) for {q.prompt}")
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


def visible_ids(spec, answers):
    by_id = {q.id: q for q in spec.questions}
    shown = {}

    def visible(q):
        if q.id in shown:
            return shown[q.id]
        ok = True
        if q.when:
            value = answers.get(q.when)
            text = str(value or "").strip().lower()
            match = q.match.strip().lower()
            ok = (
                visible(by_id[q.when])
                and {
                    "checked": value is True,
                    "unchecked": value is not True,
                    "answered": bool(text),
                    "equals": text == match,
                    "not_equals": bool(text) and text != match,
                    "contains": match in text,
                }[q.operator]
            )
        shown[q.id] = ok
        return ok

    return {q.id for q in spec.questions if visible(q)}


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
        if q.type == "text" and q.format != "text" and value:
            try:
                value = formatted(q, value.strip())
            except ValueError:
                if not partial:
                    raise
        opts = question_options(q)
        if opts and value and value not in opts and not partial:
            raise ValueError(f"Choose an available option for {q.prompt}")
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
    # any parent screens when fields move, but drop unused screens.
    active = {q.id for q in retained}
    for child in retained:
        parent = child.when
        while parent and parent not in active:
            old = questions[parent]
            if any(b.question == old.id for b in prior.bindings.values()):
                raise ValueError(
                    f"Keep a checkbox for “{old.prompt}” or remove its show-if rules in Map fields first."
                )
            variants[old.id] = {old.type: old}
            active.add(old.id)
            parent = old.when
    retained = [q for old in prior.questions for q in variants.get(old.id, {}).values()]
    return Spec(questions=retained + additions, bindings=bindings, role=prior.role)
