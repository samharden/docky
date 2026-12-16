"""Translate a small declarative subset of docassemble. Never install a ZIP."""

import io
import re
import zipfile
from pathlib import PurePosixPath

import yaml

from .model import Binding, Question, Spec

IDENT = r"[A-Za-z][A-Za-z0-9_]{0,79}"
EXPRESSION = re.compile(
    r"\$\{\s*(" + IDENT + r")(?:\s+if\s+(" + IDENT + r")\s+else\s+'')?\s*\}"
)


class ImportProblem(ValueError):
    """Only fixed, author-facing messages should cross the worker boundary."""


class InterviewLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep)
        if len(mapping) != len(node.value) or any(
            not isinstance(k, str) for k in mapping
        ):
            raise ImportProblem("Use unique text keys in the interview YAML.")
        return mapping


def records(data):
    # Disallow aliases, custom tags, merges and deep/large structures before construction.
    depth = 0
    for i, event in enumerate(yaml.parse(data, Loader=InterviewLoader)):
        if i > 30000 or getattr(event, "anchor", None) or getattr(event, "tag", None):
            raise ImportProblem("Use simple YAML without tags, anchors or aliases.")
        if isinstance(event, yaml.events.CollectionStartEvent):
            depth += 1
        elif isinstance(event, yaml.events.CollectionEndEvent):
            depth -= 1
        if depth > 12:
            raise ImportProblem("The interview YAML is nested too deeply.")
    for doc in yaml.load_all(data, Loader=InterviewLoader):
        if not isinstance(doc, dict):
            raise ImportProblem("Expected a YAML interview block.")
        yield doc


def unpack(data, limit):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        if (
            len(names) > 500
            or len(names) != len(set(names))
            or sum(m.file_size for m in z.infolist()) > limit * 3
            or any(
                n.startswith("/") or "\\" in n or ".." in PurePosixPath(n).parts
                for n in names
            )
        ):
            raise ImportProblem("Use a small package with unique, relative file paths.")
        interviews = [
            n
            for n in names
            if re.fullmatch(r"(?:[^/]+/)*data/questions/[^/]+\.ya?ml", n, re.IGNORECASE)
        ]
        if len(interviews) != 1:
            raise ImportProblem(
                "Choose a Docky ZIP or a docassemble ZIP with one YAML interview in data/questions."
            )
        entry = interviews[0]
        if z.getinfo(entry).file_size > 500000:
            raise ImportProblem("Use an interview YAML smaller than 500 KB.")
        inputs = []
        attachment = None
        for doc in records(z.read(entry)):
            if set(doc) == {"metadata"}:
                continue
            if (
                set(doc) - {"mandatory", "question", "fields", "attachment"}
                or doc.get("mandatory", True) is not True
                or ("fields" in doc) == ("attachment" in doc)
            ):
                raise ImportProblem(
                    "Only simple question and attachment blocks are supported. Code, includes and complex logic cannot be imported."
                )
            if "fields" in doc:
                if not isinstance(doc["fields"], list):
                    raise ImportProblem("Expected a list of interview fields.")
                inputs.extend(
                    (doc.get("question", "Interview"), f) for f in doc["fields"]
                )
            else:
                if attachment is not None or not isinstance(doc["attachment"], dict):
                    raise ImportProblem("Use one PDF attachment.")
                attachment = doc["attachment"]
        if not attachment or set(attachment) - {
            "name",
            "filename",
            "pdf template file",
            "fields",
        }:
            raise ImportProblem("Use one PDF template with explicit field mappings.")
        template = attachment.get("pdf template file")
        if not isinstance(template, str) or not re.fullmatch(
            r"[^/:\\]+\.pdf", template, re.IGNORECASE
        ):
            raise ImportProblem("Reference a local PDF in data/templates.")
        path = entry.rsplit("data/questions/", 1)[0] + "data/templates/" + template
        if path not in names or z.getinfo(path).file_size > limit:
            raise ImportProblem("The package PDF is missing or too large.")
        return z.read(path), template, inputs, attachment.get("fields")


def translate(info, inputs, mappings):
    variables = {}
    controls = {}
    for index, (heading, item) in enumerate(inputs):
        if not isinstance(item, dict):
            raise ImportProblem("Use simple labeled fields.")
        attrs = dict(item)
        kind = attrs.pop("datatype", "text")
        required = attrs.pop("required", True)
        parent = attrs.pop("show if", "")
        options = attrs.pop("choices", [])
        if set(attrs) == {"label", "field"}:
            prompt, var = attrs["label"], attrs["field"]
        elif len(attrs) == 1 and "field" not in attrs:
            prompt, var = next(iter(attrs.items()))
        else:
            raise ImportProblem("Use a label and variable for each field.")
        if (
            kind
            not in ("text", "yesno", "boolean", "date", "email", "number", "currency")
            or not isinstance(var, str)
            or not re.fullmatch(IDENT, var)
            or var in variables
            or type(required) is not bool
            or not isinstance(parent, str)
            or not isinstance(heading, str)
            or not isinstance(options, list)
            or not all(isinstance(s, str) for s in options)
            or any(
                t in s
                for t in ("${", "<%", "{{", "{%")
                for s in [heading, prompt, *options]
            )
        ):
            raise ImportProblem(
                "Use unique variable names, static labels and simple text or yes/no fields."
            )
        # Preserve IDs for exported Docky examples when possible.
        key = (
            var.removeprefix("docky_")
            if re.fullmatch(r"docky_q[a-z0-9_]{1,44}", var)
            else f"q_import_{index}"
        )
        check = kind in ("yesno", "boolean")
        variables[var] = Question(
            id=key,
            prompt=prompt,
            group=heading.strip()[:80] or "Interview",
            type="check" if check else "text",
            format="text" if check else kind,
            options=options,
            required=required,
            review=True,
        )
        controls[var] = parent
    for var, parent in controls.items():
        if parent:
            if parent not in variables or variables[parent].type != "check":
                raise ImportProblem("Show-if must refer to a yes/no variable.")
            variables[var].when = variables[parent].id

    fields = {f["name"]: f["id"] for f in info["fields"]}
    if len(fields) != len(info["fields"]):
        raise ImportProblem("PDF field names must be unique for docassemble import.")
    bindings = {fid: Binding() for fid in fields.values()}
    if isinstance(mappings, dict):
        mappings = [{k: v} for k, v in mappings.items()]
    if not isinstance(mappings, list) or not mappings:
        raise ImportProblem("Include explicit PDF field mappings.")
    for item in mappings:
        if not isinstance(item, dict) or len(item) != 1:
            raise ImportProblem("Map each PDF field to one variable.")
        name, value = next(iter(item.items()))
        expr = EXPRESSION.fullmatch(value.strip()) if isinstance(value, str) else None
        if (
            not expr
            or expr[1] not in variables
            or (expr[2] and expr[2] != controls[expr[1]])
        ):
            raise ImportProblem(
                "Each PDF mapping must use a declared variable such as ${ full_name }. Custom expressions cannot be imported."
            )
        if name not in fields or bindings[fields[name]].question:
            raise ImportProblem("A destination is missing from the PDF or used twice.")
        bindings[fields[name]] = Binding(question=variables[expr[1]].id)
    spec = Spec(questions=list(variables.values()), bindings=bindings)
    spec.check(info)
    return spec
