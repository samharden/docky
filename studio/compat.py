"""Optional source export. Never imports or runs docassemble."""

import io
import re
import zipfile

import yaml

from .model import FRUIT, question_options


def plain(value):
    # Restrict text that enters Markdown / Mako templates. No user code, directives or HTML.
    if not re.fullmatch(r"[\w .,!?()'’/–—:+\-]{1,200}", value):
        raise ValueError(
            "For docassemble export use simple labels and field names without template syntax."
        )
    return value


def package(state, source, license_text):
    spec = state["spec"]
    module = "docky" + state["hash"][:12]
    path = f"docassemble/{module}/"
    questions = {q.id: q for q in spec.questions}
    if any(f["type"] == "choice" for f in state["fields"]) or any(
        q.type == "choice" for q in spec.questions
    ):
        raise ValueError("Grouped choices currently require Docky export.")
    if any(
        q.when and (q.operator != "checked" or questions[q.when].when)
        for q in spec.questions
    ):
        raise ValueError("Advanced conditions require a Docky export.")
    inputs = []
    # Force controlling questions ahead of dependents for native show-if.
    for q in sorted(spec.questions, key=lambda q: bool(q.when)):
        control = {
            "label": plain(q.prompt),
            "field": "docky_" + q.id,
            "required": q.required,
        }
        if options := question_options(q):
            control["choices"] = [plain(option) for option in options]
        if q.type == "check":
            control["datatype"] = "yesno"
        if q.when:
            control["show if"] = "docky_" + q.when
        inputs.append(control)
    destinations = []
    for field in state["fields"]:
        key = spec.bindings[field["id"]].question
        if not key:
            continue
        q = questions[key]
        expr = "docky_" + q.id
        if q.when:
            expr = expr + " if docky_" + q.when + " else ''"
        destinations.append({plain(field["name"]): "$" + "{ " + expr + " }"})
    docs = [
        {"metadata": {"title": "Docky interview"}},
        {"mandatory": True, "question": "Document details", "fields": inputs},
        {
            "mandatory": True,
            "question": "Review your draft",
            "attachment": {
                "name": "Draft for review",
                "filename": "draft",
                "pdf template file": "blank.pdf",
                "fields": destinations,
            },
        },
    ]
    content = yaml.safe_dump_all(docs, sort_keys=False, allow_unicode=True, width=300)
    metadata = f"""[build-system]
requires = ["setuptools==84.2.1"]
build-backend = "setuptools.build_meta"

[project]
name = "docassemble.{module}"
version = "0.1.{state["revision"]}"
requires-python = ">=3.12"
dependencies = ["docassemble.base==1.10.21"]

[tool.setuptools.packages.find]
include = ["docassemble.{module}*"]

[tool.setuptools.package-data]
"docassemble.{module}" = ["data/questions/*.yml", "data/templates/*.pdf"]
"""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("pyproject.toml", metadata)
        z.writestr(path + "__init__.py", "")
        z.writestr(path + "data/questions/interview.yml", content)
        z.writestr(path + "data/templates/blank.pdf", source)
        z.writestr(
            "README.md",
            f"Experimental draft for isolated testing only. No live docassemble validation.\n\nInterview: docassemble.{module}:interview.yml\n",
        )
        if state["hash"] == FRUIT or state.get("parts"):
            z.writestr("LICENSE.txt", license_text)
    return out.getvalue()
