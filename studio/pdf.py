"""Short-lived PDF worker. No server or database access is needed."""

import base64
import hashlib
import io
import json
import logging
import re
import sys

import pypdfium2 as pdfium
from PIL import ImageChops
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    TextStringObject,
)
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .model import FL, Spec, resolve
from .presets import detect_jurisdiction
from .scenarios import scenarios


class FormError(ValueError):
    pass


def validate_rows(rows, width, height):
    if not isinstance(rows, list) or not 2 <= len(rows) <= 80:
        raise FormError("A multiline field needs 2–80 lines.")
    bottom = 0
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 4
            or not all(type(v) in (int, float) and 0 <= v <= 1 for v in row)
        ):
            raise FormError("Invalid writing line.")
        x, y, w, h = row
        if (
            w * width < 5
            or h * height < 5
            or x + w > 1.00001
            or y + h > 1.00001
            or y + 0.00001 < bottom
        ):
            raise FormError(
                "Place multiline rows inside the page, in order and without overlap."
            )
        bottom = y + h


def flow(value, rows, width, size):
    """Fit words to each individual ruled line and honor hard returns."""
    remaining = value
    result = []
    for _, _, w, _ in rows:
        paragraph, newline, rest = remaining.partition("\n")
        space = w * width - 4
        for i, c in enumerate(paragraph):
            space -= stringWidth(c, "Helvetica", size)
            if space < 0:
                cut = paragraph.rfind(" ", 0, i + 1)
                if cut <= 0:
                    cut = i
                result.append(paragraph[:cut])
                remaining = remaining[cut:].lstrip(" ")
                break
        else:
            result.append(paragraph)
            remaining = rest
            if not newline:
                break
    return result, bool(remaining.strip())


def ruled_appearance(writer, page, widget, rows, value):
    # A single AcroForm value, with a custom appearance for the indented first row.
    width, height = map(float, (page.cropbox.width, page.cropbox.height))
    x, y, X, Y = map(float, widget["/Rect"])
    size = min(10, min(r[3] * height for r in rows) * 0.77)
    lines, overflow = flow(value, rows, width, size)
    while overflow and size > 7.5:
        size = max(7.5, size - 0.5)
        lines, overflow = flow(value, rows, width, size)
    buf = io.BytesIO()
    canvas = Canvas(buf, pagesize=(X - x, Y - y))
    canvas.setFont("Helvetica", size)
    for line, (u, v, _, h) in zip(lines, rows, strict=False):
        canvas.drawString(
            float(page.cropbox.left) + u * width - x + 2,
            float(page.cropbox.top) - (v + h) * height - y + size * 0.23,
            line,
        )
    canvas.showPage()
    canvas.save()
    appearance = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
    stream = DecodedStreamObject()
    stream.set_data(appearance.get_contents().get_data())
    stream.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): appearance.mediabox,
            NameObject("/Resources"): appearance["/Resources"].clone(writer),
        }
    )
    widget[NameObject("/AP")] = DictionaryObject(
        {NameObject("/N"): writer._add_object(stream)}
    )
    widget[NameObject("/V")] = TextStringObject(value)
    return overflow


def widgets(page):
    for ref in page.get("/Annots", []):
        w = ref.get_object()
        if w.get("/Subtype") != "/Widget":
            continue
        parent = w if "/T" in w else w.get("/Parent")
        if not parent:
            raise FormError("Unnamed widgets require manual preparation.")
        parent = parent.get_object()
        if "/A" in w or "/AA" in w or "/AA" in parent:
            raise FormError("Use a blank PDF without active field actions.")
        yield w, parent


def field_name(field):
    """Use the complete AcroForm name, including nested partial names."""
    parts = []
    while True:
        if len(parts) >= 32 or not field.get("/T"):
            raise FormError("A field has a missing name or invalid parent chain.")
        if "/A" in field or "/AA" in field:
            raise FormError("Use a blank PDF without active field actions.")
        parts.append(str(field["/T"]))
        if "/Parent" not in field:
            return ".".join(reversed(parts))
        field = field["/Parent"]


def locations(f):
    # Existing single-widget projects predate the locations list.
    return f.get("locations") or [f]


def group_choices(f):
    if f["type"] != "check" or len(f["exports"]) < 2:
        return
    spots = sorted(
        f["locations"],
        key=lambda a: (a["page"], round(a["rect"][1] / 5) * -1, a["rect"][0]),
    )
    if len(spots) != len(f["exports"]):
        raise FormError("A choice group has ambiguous repeated option values.")
    f["type"] = "choice"
    # Some PDFs store Yes/No even for a pair labeled Male/Female.
    # Use printed labels only when both are identifiable beside their own boxes.
    captions = [spot["caption"] for spot in spots]
    if set(captions) == {"Male", "Female"} and len(spots) == 2:
        f["label"] = "Male or female"
        f["review"] = True
    else:
        captions = [spot["exports"][0][1:] for spot in spots]
    f["options"] = dict(
        zip(captions, (spot["exports"][0] for spot in spots), strict=True)
    )
    for spot, label in zip(spots, captions, strict=True):
        spot["option"] = label


def checkbox_caption(tp, f, widgets_on_page, right):
    """Read the caption next to a standalone box without crossing another widget."""
    x, y, X, Y = f["rect"]
    middle = (y + Y) / 2
    for spot in widgets_on_page:
        left, bottom, _, top = spot["rect"]
        if X <= left < right and bottom <= middle <= top:
            right = left
    inset = min(1, (Y - y) / 6)

    def line(left, end):
        return tp.get_text_bounded(left, y + inset, end, Y - inset).strip()

    if right <= X or not line(X, min(X + 16, right)):
        return ""
    raw = line(X, right)
    if len(raw.splitlines()) != 1 or not re.search(r"[a-zA-Z]", raw):
        return ""
    caption = " ".join(raw.split())
    if caption.lower() in {"none", "yes", "no", "n/a", "other"}:
        # A short answer alone loses the subject. Keep a prompt on the same line.
        left_text = line(max(0, x - 165), x).splitlines()
        if not left_text or not left_text[-1].endswith((":", "?")):
            return ""
        caption = " ".join(left_text[-1].split()) + " " + caption
    return caption if len(caption) <= 200 else ""


def inspect(data):
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise FormError("Protected PDF. Upload an unprotected blank copy.")
    if not 1 <= len(reader.pages) <= 40:
        raise FormError("Choose a document with 1–40 pages.")
    root = reader.root_object
    if (
        "/XFA" in root.get("/AcroForm", {})
        or any(k in root for k in ["/AA", "/Names"])
        or not isinstance(root.get("/OpenAction", []), list)
    ):
        raise FormError("Use a simple AcroForm without actions, attachments or XFA.")
    doc = pdfium.PdfDocument(data)
    fields, pages, seen = [], [], {}
    header_samples = []
    total = 0
    for number, page in enumerate(reader.pages, 1):
        width, height = page.cropbox.width, page.cropbox.height
        if page.rotation or min(width, height) < 5 or max(width, height) > 1800:
            raise FormError("Use standard, unrotated pages up to 25 inches.")
        tp = doc[number - 1].get_textpage()
        if number <= 4:
            header_samples.append(tp.get_text_range()[:2000])
        count = 0
        spots, unnamed_boxes = [], []
        for w, field in widgets(page):
            total += 1
            if total > 500:
                raise FormError("This document has more than 500 field locations.")
            name = field_name(field)
            if name in seen and seen[name][0] is not field:
                raise FormError(
                    "Different PDF fields share the same full name. Rename the conflicting fields before import."
                )
            if (
                field.get("/V") not in (None, "", "/Off")
                or field.get("/DV") not in (None, "", "/Off")
                or w.get("/AS", "/Off") != "/Off"
            ):
                raise FormError(
                    "This form contains answers or defaults. Use a public blank original."
                )
            ft = field.get("/FT")
            exports = (
                [str(s) for s in w.get("/AP", {}).get("/N", {}) if s != "/Off"]
                if ft == "/Btn"
                else []
            )
            kind = (
                "text"
                if ft == "/Tx"
                else "check"
                if ft == "/Btn" and len(exports) == 1
                else "unsupported"
            )
            if field.get("/Ff", 0) & (1 | 1 << 16):
                kind = "unsupported"
            x, y, X, Y = map(float, w["/Rect"])
            near = " ".join(
                tp.get_text_bounded(max(0, x - 155), y - 3, X, Y + 13).split()
            )[:130]
            label = str(field.get("/TU", "")).strip()
            has_tooltip = bool(re.search(r"[a-zA-Z]", label))
            if not has_tooltip:
                label = name.replace("_", " ")
                if (
                    re.fullmatch(
                        r"(?:text|field|check box)\s*\d+", label, re.IGNORECASE
                    )
                    and near
                ):
                    label = near
            size = re.search(r"([\d.]+)\s+Tf", str(field.get("/DA", "")))
            entry = {
                "id": f"f{len(fields)}",
                "page": number,
                "name": name,
                "label": label[:200],
                "type": kind,
                "exports": exports,
                "near": near,
                "rect": [x, y, X, Y],
                "box": [
                    (x - page.cropbox.left) / width,
                    (page.cropbox.top - Y) / height,
                    (X - x) / width,
                    (Y - y) / height,
                ],
                "font": float(size[1]) if size else 0,
                "limit": field.get("/MaxLen"),
            }
            if "/DockyRows" in field:
                if (
                    kind != "text"
                    or not field.get("/Ff", 0) & 4096
                    or w is not field
                    or len(str(field["/DockyRows"])) > 12000
                ):
                    raise FormError("Invalid multiline field.")
                rows = json.loads(str(field["/DockyRows"]))
                validate_rows(rows, width, height)
                left, top, wid, high = entry["box"]
                if any(
                    u < left - 0.00001
                    or v < top - 0.00001
                    or u + rw > left + wid + 0.00001
                    or v + rh > top + high + 0.00001
                    for u, v, rw, rh in rows
                ):
                    raise FormError("Writing lines must stay within their field.")
                entry["rows"] = rows
            spot = {
                key: entry[key]
                for key in ("page", "rect", "box", "near", "font", "exports")
            }
            spots.append(spot)
            if kind == "check":
                if not has_tooltip and re.fullmatch(
                    r"check[\s_]*box[\s_]*\d+", name, re.IGNORECASE
                ):
                    unnamed_boxes.append(entry)
                text = tp.get_text_bounded(X, y - 1, X + 45, Y + 2).strip()
                match = re.match(r"(Male|Female)\b", text, re.IGNORECASE)
                spot["caption"] = match[1].capitalize() if match else ""
            if name in seen:
                logical = seen[name][1]
                if logical["type"] != kind:
                    raise FormError("Inconsistent widgets under one field name.")
                logical["locations"].append(spot)
                logical["exports"] = list(dict.fromkeys(logical["exports"] + exports))
            else:
                entry["locations"] = [spot]
                if ft == "/Sig":
                    entry["signature"] = True
                fields.append(entry)
                seen[name] = (field, entry)
            count += 1
        for entry in unnamed_boxes:
            if len(entry.get("locations", [])) != 1:
                continue
            caption = checkbox_caption(tp, entry, spots, float(page.cropbox.right))
            if caption:
                entry["printed"] = True
                entry["label"] = caption
                entry["near"] = entry["locations"][0]["near"] = caption[:130]
        pages.append(count)
    for f in fields:
        group_choices(f)
    jurisdiction = detect_jurisdiction("\n".join(header_samples))
    return {
        "fields": fields,
        "pages": pages,
        "hash": hashlib.sha256(data).hexdigest(),
        "checkboxCaptions": True,
        **({"jurisdiction": jurisdiction} if jurisdiction else {}),
    }


def picture(doc, index, scale):
    page = doc[index]
    return page.render(scale=scale, draw_annots=True).to_pil().convert("RGB")


def opened(data):
    doc = pdfium.PdfDocument(data)
    doc.init_forms()
    return doc


def preview(data, page):
    doc = opened(data)
    if not 1 <= page <= len(doc):
        raise FormError("No such page.")
    out = io.BytesIO()
    picture(doc, page - 1, min(2.5, 2100 / max(doc.get_page_size(page - 1)))).save(
        out, "PNG"
    )
    return out.getvalue()


def record_issue(issues, spec, f, want, actual, reason, suggestion=""):
    issues.append(
        {
            "id": f["id"],
            "page": f["page"],
            "field": f["name"],
            "expected": want,
            "actual": actual,
            "reason": reason,
            "suggestion": suggestion,
            "question": spec.bindings[f["id"]].question,
        }
    )


def fill(data, info, spec, answers, *, test=False, partial=False):
    """Build new PDF bytes from the original for both draft pages and checked outputs."""
    try:
        values = resolve(spec, answers, test=test, partial=partial, info=info)
    except ValueError as exc:
        raise FormError(str(exc)) from exc
    writer = PdfWriter(clone_from=io.BytesIO(data))
    inputs, issues = {}, []

    ruled = {}
    buttons = {}
    for f in info["fields"]:
        val = values[f["id"]]
        if f["type"] == "text" and val:
            if f.get("rows"):
                ruled[f["name"]] = (f, val)
                continue
            for spot in locations(f):
                width = spot["rect"][2] - spot["rect"][0]
                if (f["limit"] and len(val) > f["limit"]) or stringWidth(
                    val, "Helvetica", spot["font"] or 10
                ) > width - 3:
                    record_issue(
                        issues,
                        spec,
                        {**f, "page": spot["page"]},
                        "Fits field",
                        "May overflow",
                        "Review length and layout",
                    )
            inputs[f["name"]] = val
        if f["type"] == "check":
            buttons[f["name"]] = f["exports"][0] if val else "/Off"
        if f["type"] == "choice":
            if val and val not in f["options"]:
                raise FormError("Choose a listed option for " + f["name"])
            buttons[f["name"]] = f["options"].get(val, "/Off")
    if ruled:
        writer.set_need_appearances_writer(False)
        for page in writer.pages:
            for widget, field in widgets(page):
                pair = ruled.get(field_name(field))
                if pair:
                    f, val = pair
                    if ruled_appearance(writer, page, widget, f["rows"], val):
                        if not partial:
                            raise FormError(
                                "Shorten the answer to fit the printed lines — "
                                + f["label"]
                            )
                        record_issue(
                            issues,
                            spec,
                            f,
                            "Fits field",
                            "May overflow",
                            "Shorten the multiline answer",
                        )
    if inputs:
        writer.update_page_form_field_values(None, inputs, auto_regenerate=False)
    # Shared buttons have one field value but independent on/off appearances.
    # Do not let a later, unselected child overwrite the parent's selected value.
    if buttons:
        writer.set_need_appearances_writer(False)
        for page in writer.pages:
            for widget, field in widgets(page):
                selected = buttons.get(field_name(field))
                if selected is None:
                    continue
                field[NameObject("/V")] = NameObject(selected)
                state = selected if selected in widget["/AP"]["/N"] else "/Off"
                widget[NameObject("/AS")] = NameObject(state)
                if widget is not field:
                    widget.pop("/V", None)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue(), values, issues


def generate(data, info, spec, answers, expected=None):
    result, values, issues = fill(data, info, spec, answers, test=expected is not None)

    reader = PdfReader(io.BytesIO(result))
    original, filled = opened(data), opened(result)
    stored = {}
    for idx, page in enumerate(reader.pages):
        fields = {
            f["name"]: f
            for f in info["fields"]
            if any(spot["page"] == idx + 1 for spot in locations(f))
        }
        if not fields:
            continue
        before, after = (picture(doc, idx, 2) for doc in (original, filled))
        diff = ImageChops.difference(before, after).convert("L")
        remaining = {
            (f["name"], tuple(spot["rect"])): spot
            for f in fields.values()
            for spot in locations(f)
            if spot["page"] == idx + 1
        }
        for w, p in widgets(page):
            name = field_name(p)
            spot = remaining.pop((name, tuple(map(float, w["/Rect"]))), None)
            if spot is None:
                raise FormError("A widget moved or changed identity during rendering.")
            f = {**fields[name], **spot}
            fid = f["id"]
            checkbox = f["type"] == "check"
            choice = f["type"] == "choice"
            val = p.get("/V", "/Off" if checkbox or choice else "")
            visible = bool(val)
            if checkbox or choice:
                state = val if val in spot["exports"] else "/Off"
                if state != w.get("/AS", "/Off") or val not in [
                    "/Off",
                    *fields[name]["exports"],
                ]:
                    record_issue(
                        issues,
                        spec,
                        f,
                        state,
                        w.get("/AS", "/Off"),
                        "Checkbox appearance disagrees",
                    )
                visible = state != "/Off"
                if choice:
                    val = next((k for k, v in f["options"].items() if v == val), "")
                else:
                    val = val != "/Off"
            stored[fid] = val
            want = (
                values[fid]
                if expected is None
                else expected.get((fields[name]["page"], name), "")
            )
            if checkbox:
                want = bool(want)
            if val != want:
                suggestion = (
                    "q4"
                    if info["hash"] == FL
                    and f["name"] == "Petitioner printed name"
                    and expected
                    and any(q.id == "q4" for q in spec.questions)
                    else ""
                )
                record_issue(
                    issues, spec, f, want, val, "Unexpected field value", suggestion
                )
            left, top, width, height = f["box"]
            W, H = diff.size
            region = diff.crop(
                (
                    int(left * W),
                    int(top * H),
                    int((left + width) * W),
                    int((top + height) * H),
                )
            )
            if visible and region.getextrema()[1] < 40:
                record_issue(
                    issues,
                    spec,
                    f,
                    "Visible answer",
                    "No visible change",
                    "Inspect rendered field",
                )
        if remaining:
            raise FormError("Missing widget after rendering.")
    return {
        "pdf": base64.b64encode(result).decode(),
        "issues": issues,
        "stored": stored,
    }


def main():
    req = json.load(sys.stdin)
    data = base64.b64decode(req["data"])
    if data.startswith(b"PK") and req["op"] != "import-da":
        from . import word

        try:
            return word.run(req, data)
        except word.WordError as exc:
            raise FormError(str(exc)) from None
        except Exception:  # noqa: BLE001 - avoid echoing document content
            raise FormError("Could not process this Word template. Use a standard DOCX with simple fields.") from None
    if req["op"] == "import-da":
        from . import import_da

        try:
            pdf, filename, inputs, mappings = import_da.unpack(data, req["limit"])
            info = inspect(pdf)
            spec = import_da.translate(info, inputs, mappings)
            return {
                "pdf": base64.b64encode(pdf).decode(),
                "filename": filename,
                "info": info,
                "spec": spec.model_dump(),
            }
        except (import_da.ImportProblem, FormError) as exc:
            raise FormError(str(exc)) from None
        except Exception:  # noqa: BLE001 - do not expose uploaded content
            raise FormError(
                "Invalid docassemble package or incompatible interview fields."
            ) from None
    if req["op"] in ("combine", "part"):
        writer = PdfWriter()
        if req["op"] == "combine":
            for i, encoded in enumerate(req["files"], 1):
                reader = PdfReader(io.BytesIO(base64.b64decode(encoded)))
                for ref in reader.root_object["/AcroForm"]["/Fields"]:
                    field = ref.get_object()
                    field[NameObject("/T")] = TextStringObject(
                        f"Part{i}_" + str(field["/T"])
                    )
                writer.append(reader, import_outline=False)
        else:
            reader = PdfReader(io.BytesIO(data))
            writer.append(
                reader, pages=(req["start"] - 1, req["end"]), import_outline=False
            )
        writer.set_need_appearances_writer(False)
        buf = io.BytesIO()
        writer.write(buf)
        return {"pdf": base64.b64encode(buf.getvalue()).decode()}
    if req["op"] in ("prepare", "detect", "normalize"):
        from . import flat

        if req["op"] == "detect":
            return flat.detect(data, req["page"])
        pdf = (
            flat.normalize(data)
            if req["op"] == "normalize"
            else flat.prepare(data, req["items"])
        )
        return {"pdf": base64.b64encode(pdf).decode()}
    if req["op"] == "lookup-image":
        doc = pdfium.PdfDocument(data)
        index = req["page"] - 1
        if not 0 <= index < len(doc):
            raise FormError("No such page.")
        width, height = doc.get_page_size(index)
        img = picture(doc, index, 1567 / max(width, height)).convert("L")
        if min(img.size) < 280 or max(img.size) > 1568:
            raise FormError(
                "This page shape is outside Jev’s image limits. Use local detection."
            )
        out = io.BytesIO()
        img.save(out, "PNG")
        return {
            "png": base64.b64encode(out.getvalue()).decode(),
            "width": width,
            "height": height,
        }
    if req["op"] == "inspect":
        return inspect(data)
    if req["op"] == "page":
        return {"png": base64.b64encode(preview(data, req["page"])).decode()}
    info, spec = req["info"], Spec.model_validate(req["spec"])
    if req["op"] == "preview":
        result, _, issues = fill(data, info, spec, req["answers"], partial=True)
        page = req["page"]
        return {
            "png": base64.b64encode(preview(result, page)).decode(),
            "overflow": [i["field"] for i in issues if i["page"] == page],
        }
    if req["op"] == "render":
        return generate(data, info, spec, req["answers"])
    cases = []
    for name, answers, expected in scenarios(info["hash"]):
        cases.append(
            dict(
                name=name,
                answers=answers,
                **generate(data, info, spec, answers, expected),
            )
        )
    if not cases:
        index = {f["id"]: (f["page"], f["name"]) for f in info["fields"]}
        for example in req["examples"]:
            expected = {index[k]: v for k, v in example["expected"].items()}
            cases.append(
                dict(
                    name=example["name"],
                    answers=example["answers"],
                    **generate(data, info, spec, example["answers"], expected),
                )
            )
    return {"cases": cases}


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        print(json.dumps(main()))
    except FormError as exc:
        print(json.dumps({"error": str(exc)}))
    except Exception:  # noqa: BLE001 - never expose parser data to the client
        print(
            json.dumps(
                {
                    "error": "PDF parsing or rendering failed. Use a valid blank AcroForm."
                }
            )
        )
