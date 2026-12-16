"""Compose immutable packet templates and keep the original interviews independent."""

import base64
import json
import re

from fastapi import HTTPException
from pydantic import Field

from .model import Spec, Strict, static_default_key


class Part(Strict):
    name: str = Field(min_length=1, max_length=120)
    start: int = Field(ge=1, le=40)
    end: int = Field(ge=1, le=40)


def restore_parts(info, parts):
    if not isinstance(parts, list) or not 2 <= len(parts) <= 40:
        raise ValueError
    end = 0
    checked = []
    for raw in parts:
        part = Part.model_validate(raw)
        if part.start != end + 1 or part.end < part.start:
            raise ValueError
        checked.append(part.model_dump())
        end = part.end
    if end != len(info["pages"]):
        raise ValueError
    info["parts"] = checked


class Member(Strict):
    id: str
    revision: int


class Packet(Strict):
    name: str = Field(min_length=1, max_length=72)
    members: list[Member] = Field(min_length=2, max_length=40)
    merge: dict[str, str] = Field(default_factory=dict, max_length=500)


def plan(rows):
    questions = []
    bindings = {}
    parts = []
    offers = {}
    sources = {}
    offset = widgets = 0
    for n, row in enumerate(rows, 1):
        info = json.loads(row["info"])
        spec = Spec.model_validate_json(row["spec"])
        if info.get("parts") or info.get("word") or not info["fields"]:
            raise ValueError("Select individual fillable documents for a packet.")
        if set(spec.blockers(info)) - {"Review flagged questions."}:
            raise ValueError(
                "Resolve the mapping checks in " + row["document_name"] + " first."
            )
        part = {
            "name": row["document_name"],
            "start": offset + 1,
            "end": offset + len(info["pages"]),
        }
        parts.append(part)
        offset = part["end"]
        widgets += sum(info["pages"])
        if offset > 40 or widgets > 500:
            raise ValueError(
                "A packet can have at most 40 pages and 500 widget locations."
            )
        ids = {q.id: f"q{n}_{k}" for k, q in enumerate(spec.questions)}
        for q in spec.questions:
            key = ids[q.id]
            linked = [
                f for f in info["fields"] if spec.bindings[f["id"]].question == q.id
            ]
            sources[key] = (
                n,
                tuple(sorted(linked[0].get("options", {}))) if linked else (),
                bool(linked and linked[0].get("rows")),
            )
            questions.append(
                q.model_copy(
                    update={
                        "id": key,
                        "when": ids.get(q.when, ""),
                        "default_rules": [
                            r.model_copy(update={"when": ids[r.when]})
                            for r in q.default_rules
                            if r.when in ids
                        ],
                        "group": (
                            f"{n} · " + row["document_name"][:32] + " · " + q.group
                        )[:80],
                    }
                )
            )
        for f in info["fields"]:
            old = spec.bindings[f["id"]]
            bindings[f"f{len(bindings)}"] = old.model_copy(
                update={"question": ids.get(old.question, "")}
            )
    controls = {q.when for q in questions} | {
        r.when for q in questions for r in q.default_rules
    }

    def signature(q):
        return (
            q.type,
            q.format,
            q.transform,
            q.default_today,
            static_default_key(q),
            q.preset,
            tuple(q.options),
            sources[q.id][1:],
        )

    for i, q in enumerate(questions):
        if q.when or q.default_rules or q.id in controls:
            continue
        candidates = [
            other
            for other in questions[:i]
            if sources[other.id][0] != sources[q.id][0]
            and not other.when
            and not other.default_rules
            and other.id not in controls
            and signature(q) == signature(other)
        ]
        if candidates:

            def words(text):
                return set(re.findall(r"\w+", text.lower())) - {
                    "the",
                    "of",
                    "your",
                    "what",
                    "is",
                    "a",
                }

            options = sorted(
                candidates,
                key=lambda other: (
                    other.prompt.casefold() != q.prompt.casefold(),
                    -len(words(q.prompt) & words(other.prompt)),
                ),
            )
            offers[q.id] = [other.id for other in options]
    return Spec(questions=questions, bindings=bindings), parts, offers


def combine(spec, merge, offers):
    by_id = {q.id: q for q in spec.questions}
    for key, target in merge.items():
        if target not in offers.get(key, []) or target in merge:
            raise ValueError("Choose an earlier compatible, independent question.")
        by_id[target].required |= by_id[key].required
        by_id[target].review |= by_id[key].review
    for binding in spec.bindings.values():
        binding.question = merge.get(binding.question, binding.question)
    spec.questions = [q for q in spec.questions if q.id not in merge]


def install(app, db, current, worker, store, limit):
    @app.post("/api/workspaces/{wid}/packet/{action}")
    def packet(wid: str, action: str, body: Packet):
        if action not in ("plan", "create"):
            raise HTTPException(404)
        with db() as con:
            rows = []
            for member in body.members:
                row = current(
                    con,
                    member.id,
                    member.revision,
                    include_source=True,
                    include_info=True,
                    include_spec=True,
                    include_names=True,
                )
                if row["workspace"] != wid or any(
                    r["document"] == row["document"] for r in rows
                ):
                    raise HTTPException(422, "Select distinct PDFs in this project.")
                rows.append(row)
                if sum(len(r["source"]) for r in rows) > limit:
                    raise HTTPException(413, "The packet exceeds the PDF size limit.")
        try:
            spec, parts, offers = plan(rows)
            if action == "plan":
                return {"questions": spec.questions, "offers": offers}
            combine(spec, body.merge, offers)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        data = base64.b64decode(
            worker(
                "combine",
                b"",
                files=[base64.b64encode(r["source"]).decode() for r in rows],
            )["pdf"]
        )
        if len(data) > limit:
            raise HTTPException(413, "The combined PDF exceeds the size limit.")
        info = worker("inspect", data)
        info["parts"] = parts
        expected = [
            f"Part{i}_" + f["name"]
            for i, r in enumerate(rows, 1)
            for f in json.loads(r["info"])["fields"]
        ]
        if [f["name"] for f in info["fields"]] != expected:
            raise HTTPException(
                422,
                "The PDF field order changed during assembly. Check the original documents.",
            )
        try:
            spec.check(info)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        with db() as con:
            con.execute("BEGIN IMMEDIATE")
            for member in body.members:
                current(
                    con,
                    member.id,
                    member.revision,
                    include_info=False,
                    include_spec=False,
                    include_names=False,
                )
            return store(
                con,
                wid,
                body.name,
                body.name + " · Packet.pdf",
                info,
                data,
                spec,
                body.name,
            )
