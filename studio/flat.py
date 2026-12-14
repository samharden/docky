"""Local scan processing and preparation of ordinary AcroForm copies."""

import csv
import io
import itertools
import json
import re
import shutil
import subprocess

import pypdfium2 as pdfium
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, NameObject, TextStringObject
from reportlab.lib.colors import Color, black
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from .model import placement_order
from .pdf import FormError, picture, validate_rows, widgets


def normalize(data):
    if data.startswith((b"\xff\xd8", b"\x89PNG")):
        image = Image.open(io.BytesIO(data), formats=["JPEG", "PNG"])
        if image.width * image.height > 40000000 or min(image.size) < 50:
            raise FormError("Use a scan between 50 pixels per side and 40 megapixels.")
        image = ImageOps.exif_transpose(image).convert("RGBA")
        page = Image.new("RGB", image.size, "white")
        page.paste(image, mask=image.getchannel("A"))
        page.thumbnail((3200, 3200))
        scale = 792 / max(page.size)
        w, h = page.width * scale, page.height * scale
        buf = io.BytesIO()
        c = Canvas(buf, pagesize=(w, h))
        if page.width * page.height > 3000000:
            encoded = io.BytesIO()
            page.save(encoded, "JPEG", quality=91)
            page_source = ImageReader(encoded)
        else:
            page_source = ImageReader(page)
        c.drawImage(page_source, 0, 0, w, h)
        c.showPage()
        c.save()
        return buf.getvalue()
    reader = PdfReader(io.BytesIO(data))
    if (
        reader.is_encrypted
        or len(reader.pages) > 40
        or not any(p.rotation for p in reader.pages)
    ):
        return data
    if any(any(widgets(p)) for p in reader.pages):
        return data
    writer = PdfWriter(clone_from=reader)
    for page in writer.pages:
        if page.rotation:
            page.transfer_rotation_to_content()
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def ocr(image):
    if not shutil.which("tesseract"):
        return [], "Install Tesseract for scanned labels, or enter them manually."
    buf = io.BytesIO()
    image.save(buf, "PNG")
    try:
        out = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "11", "tsv"],
            input=buf.getvalue(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=12,
        )
    except (OSError, subprocess.SubprocessError):
        return [], "OCR was unavailable. Review the detected positions and type labels."
    words = []
    for r in csv.DictReader(
        io.StringIO(out.stdout.decode("utf8", "replace")),
        delimiter="\t",
        quoting=csv.QUOTE_NONE,
    ):
        if r.get("level") == "5" and r.get("text"):
            x, y, w, h = [int(r[k]) for k in ("left", "top", "width", "height")]
            words.append((x, y, x + w, y + h, r["text"]))
    return words, ""


def candidates(image, scale):
    # Thin horizontal ink runs mark writing lines. A short pair with side rails is a box.
    W, H = image.size
    pixels = image.point(lambda v: 1 if v < 158 else 0).tobytes()
    minimum = max(6, round(6 * scale))
    runs = re.compile(b"\x01{%d,}" % minimum)
    rows = {}
    for y in range(H):
        for m in runs.finditer(pixels, y * W, (y + 1) * W):
            a, b = m.start() - y * W, m.end() - y * W
            rows.setdefault(y, []).append((a, b))
    found = []
    for y, r in rows.items():
        for a, b in r:
            width = b - a
            if a < 2 or b >= W - 2 or y < 16 * scale or y > H - 4 or width > W * 0.9:
                continue
            if any(
                abs(a - x) < 4 * scale and abs(b - end) < 4 * scale
                for k in range(y - round(3 * scale), y)
                for x, end in rows.get(k, ())
            ):
                continue
            if width >= 24 * scale:
                # A line immediately above is a height constraint, not a duplicate.
                # Look inside the endpoints to avoid touching the printed label.
                margin = round(2 * scale)
                top = round(y - 13 * scale)
                for k in range(y - round(2 * scale), top - 1, -1):
                    if pixels[k * W + a + margin : k * W + b - margin].count(1) >= max(
                        3, round(scale)
                    ):
                        top = k + round(scale)
                        break
                if y - top >= 7 * scale:
                    found.append(("text", a, top, b, y))
            elif 7 * scale <= width <= 23 * scale:
                for t in range(
                    y + round(0.76 * width), min(H, y + round(width * 1.25) + 1)
                ):
                    if not any(
                        abs(a - x) < 2 * scale and abs(b - end) < 2 * scale
                        for x, end in rows.get(t, ())
                    ):
                        continue
                    edge = max(2, round(scale * 1.6))
                    if any(
                        1 in pixels[k * W + a : k * W + b]
                        for k in (y - edge, t + edge * 2)
                    ):
                        continue
                    # Letters such as E have an internal crossbar. Empty boxes
                    # need both side rails and a clear interior.
                    if any(
                        pixels[k * W + a + edge : k * W + b - edge].count(1)
                        > width * 0.23
                        for k in range(y + edge, t - edge)
                    ):
                        continue
                    if all(
                        sum(
                            1 in pixels[k * W + x : k * W + x + edge]
                            for k in range(y, t)
                        )
                        > 0.7 * (t - y)
                        for x in [a, b - edge]
                    ):
                        found.append(("check", a, y, b, t + 1))
                    break
            if len(found) >= 120:
                return found
    return found


def empty_marks(tp, words, native, left, top, scale):
    """Recover spaced parentheses and brackets, ignoring ordinary parenthetical text."""
    if native:
        # Use PDFium character indices directly. Unicode string offsets can differ.
        marks = []
        for i in range(min(tp.count_chars(), 60000)):
            code = pdfium.raw.FPDFText_GetUnicode(tp, i)
            if code not in (40, 41, 91, 93):
                continue
            a, b, c, d = tp.get_charbox(i)
            marks.append(
                (
                    (a - left) * scale,
                    (top - d) * scale,
                    (c - left) * scale,
                    (top - b) * scale,
                    chr(code),
                )
            )
    else:
        marks = words
    for first, last in itertools.pairwise(marks):
        a, b, c, d, ch = first
        e, f, _g, _h, close = last
        if (ch, close) not in (("(", ")"), ("[", "]")) or abs(f - b) > scale * 2:
            continue
        if (
            not 5.5 * scale <= e - c <= 30 * scale
            or not 5 * scale <= d - b <= 20 * scale
        ):
            continue
        mid = (c + e) / 2
        size = min(e - c - 0.3 * scale, max(6 * scale, d - b))
        yield (
            "check",
            mid - size / 2,
            (b + d - size) / 2,
            mid + size / 2,
            (b + d + size) / 2,
        )


def text_label(before, after, below, above):
    # Courts often place the prompt to the right of the blank or below it.
    hint = re.search(r"\{([^{}]+)\}\s*$", before)
    if hint:
        return hint[1].strip().capitalize()
    if re.match(r"judicial circuit\b", after, re.IGNORECASE):
        return "Judicial circuit"
    if re.match(r"c\s*ounty\b", after, re.IGNORECASE) and not before.endswith(":"):
        return "County"
    if re.search(r"\bsignature\b", before, re.IGNORECASE) or (
        not before and re.match(r"signature\b", below, re.IGNORECASE)
    ):
        return ""
    if not before and below and len(below) < 65:
        return below
    return before or above


def detect(data, number):
    doc = pdfium.PdfDocument(data)
    if not 1 <= number <= len(doc):
        raise FormError("No such page.")
    page = doc[number - 1]
    tp = page.get_textpage()
    scale = min(3, 2400 / max(page.get_size()))
    img = picture(doc, number - 1, scale).convert("L")
    W, H = img.size
    left, _, _, top = page.get_bbox()
    native = len(re.sub(r"[\W_]", "", tp.get_text_bounded())) > 4
    words, warning = ([], "") if native else ocr(img)

    def caption(x, y, X, Y):
        x, y, X, Y = max(0, x), max(0, y), min(W, X), min(H, Y)
        if X <= x or Y <= y:
            return ""
        if native:
            text = tp.get_text_bounded(
                left + x / scale, top - Y / scale, left + X / scale, top - y / scale
            )
        else:
            text = " ".join(
                w
                for a, b, c, d, w in words
                if x <= (a + c) / 2 <= X and y <= (b + d) / 2 <= Y
            )
        return " ".join(text.replace("_", " ").split()).strip(" .,;:-|[]☐")[:170]

    shapes = candidates(img, scale)
    for mark in empty_marks(tp, words, native, left, top, scale):
        _, x, y, X, Y = mark
        if not (0 <= x < X <= W and 0 <= y < Y <= H):
            continue
        # Reject "(s)", inline references and other occupied slots.
        interior = img.crop((round(x + 1), round(y), round(X - 1), round(Y)))
        if interior.getextrema()[0] < 140:
            continue
        shapes.append(mark)
    shapes.sort(key=lambda s: (round(s[4] / (4 * scale)), s[1]))
    fields = []
    section = None
    for kind, x, y, X, Y in shapes[:120]:
        # Only continue a broad, right-aligned run when the next row has
        # no new prompt. The first blank can start mid-sentence.
        if (
            kind == "text"
            and fields
            and fields[-1]["type"] == "text"
            and X - x >= W * 0.39
        ):
            prior = fields[-1]
            a, b, w, h = prior.get("lines", [prior["box"]])[-1]
            gap = Y - (b + h) * H
            if (
                8 * scale <= gap <= 24 * scale
                and abs(X - (a + w) * W) <= 14 * scale
                and x <= a * W + 5 * scale
                and w * W >= 44 * scale
                and not caption(0, Y - min(gap - 1, 10.5 * scale), x, Y)
                and not caption(X, Y - min(gap - 1, 10.5 * scale), W, Y)
                and not caption(x + 2, (b + h) * H + 2.5 * scale, X - 2, Y - scale)
                and len(prior.get("lines", [])) < 79
            ):
                if "lines" not in prior and prior["label"].startswith("Text field "):
                    hint = caption(0, (b + h) * H - 10.5 * scale, a * W, (b + h) * H)
                    prior["label"] = (
                        re.sub(
                            r"[: ]*\{(?:explain|describe)\}$",
                            "",
                            hint,
                            flags=re.IGNORECASE,
                        )
                        or prior["label"]
                    )
                prior.setdefault("lines", []).append(
                    [x / W, y / H, (X - x) / W, (Y - y) / H]
                )
                continue
        if kind == "check":
            # Clip to the next option on the same baseline.
            end = min(
                [X + 220 * scale]
                + [a for _, a, b, _, d in shapes if a > X and b <= (y + Y) / 2 <= d]
            )
            label = caption(X, y - scale, end, Y + scale).lstrip(") ]").rstrip("( [")
            label = re.split(r"\s+to the person\b", label, flags=re.IGNORECASE)[0]
            if native and re.search(r"\w", caption(x + 1, y + 1, X - 1, Y - 1)):
                continue
        else:
            row_top = Y - 10.5 * scale
            before = caption(x - 155 * scale, row_top, x, Y)
            after = caption(X, row_top, X + 120 * scale, Y)
            below = caption(x, Y + scale * 2, X, Y + 14 * scale)
            above = caption(x, y - 13 * scale, X, y + 5 * scale)
            label = text_label(before, after, below, above)
            if re.search(r"\{(?:explain|describe)\}$", before, re.IGNORECASE):
                prompt = caption(0, row_top, x, Y)
                if len(prompt) < 36:
                    prompt = (
                        caption(0, row_top - 13 * scale, W, row_top - scale)
                        + " "
                        + prompt
                    )
                label = (
                    re.sub(
                        r"[: ]*\{(?:explain|describe)\}$",
                        "",
                        prompt,
                        flags=re.IGNORECASE,
                    ).strip()[:170]
                    or label
                )
                if ". " in label and not re.match(r"^\d+\.", label):
                    label = label.rsplit(". ", 1)[-1]
            # Short underlines in a sentence often stand for option ticks.
            if X - x < 36 * scale:
                right = min(
                    [W]
                    + [a for _, a, b, _, d in shapes if a > X and b <= (y + Y) / 2 <= d]
                )
                option = caption(X, row_top, right, Y).strip(" ,.")
                if not option and before:
                    option = caption(0, Y + 2 * scale, W, Y + 14 * scale)
                    if re.match(r"of (?:paternity|marriage)\b", option, re.IGNORECASE):
                        option = " ".join(option.split()[:2])
                    else:
                        option = ""
                if re.match(r"^(?:is,? or|will be|or$)", option, re.IGNORECASE):
                    context = caption(0, row_top - 13 * scale, W, row_top - scale)
                    context = re.split(r",? Florida (?:Family|Supreme)", context)[0]
                    label = context[:130] + (
                        " — Will be filed"
                        if option.lower().startswith("will")
                        else " — Already filed"
                    )
                    kind = "check"
                elif re.match(
                    r"^(?:of |for support|other|final judgment|most recent|week|month|personally known|produced identification)",
                    option,
                    re.IGNORECASE,
                ):
                    label = re.sub(r" or$", "", option.split(",")[0].strip())
                    if option.lower() == "other" and re.match(
                        r"week\b",
                        caption(0, Y + scale * 2, W, Y + 14 * scale),
                        re.IGNORECASE,
                    ):
                        label = "Other week"
                    kind = "check"
                if kind == "check":
                    center = (X + x) / 2
                    x, X = center - (Y - y) / 2, center + (Y - y) / 2
            if before.endswith("$") and before and before[0].islower():
                label = caption(0, row_top, x, Y)
            # Two blocks can have identical labels but refer to different people.
            if label.lower() in ("name", "printed name", "full name"):
                heading = caption(
                    x - 110 * scale, Y - 22 * scale, x + 175 * scale, Y - 11 * scale
                )
                if re.fullmatch(
                    r"(?:other party|petitioner|respondent|plaintiff|defendant)(?: or (?:his/her |their )?attorney)?",
                    heading,
                    re.IGNORECASE,
                ):
                    section = (heading, X, Y)
                elif re.fullmatch(r"signature of .{2,62}", heading, re.IGNORECASE):
                    section = ("Signer", X, Y)
                else:
                    section = None
                if re.match(r"is filing\b", after, re.IGNORECASE):
                    label = "Name of person filing"
            if section and re.fullmatch(
                r"(?:printed |full )?name|(?:mailing |street )?address|city.*|(?:telephone|phone|fax)(?: number)?|e-?mail.*",
                label,
                re.IGNORECASE,
            ):
                title, edge, baseline = section
                if abs(X - edge) < 40 * scale and 0 <= Y - baseline <= 22 * scale:
                    label = f"{title} — {label}"
                    section = (title, X, Y)
            if not label and (before or re.match(r"signature\b", below, re.IGNORECASE)):
                continue
        if re.search(r"\bsignature\b", label, re.IGNORECASE):
            continue
        fields.append(
            {
                "page": number,
                "type": kind,
                "label": label
                or ("Checkbox" if kind == "check" else "Text field")
                + " "
                + str(len(fields) + 1),
                "box": [x / W, y / H, (X - x) / W, (Y - y) / H],
            }
        )
    return {
        "items": fields,
        "method": "PDF text" if native else "Scan · OCR" if not warning else "Scan",
        "warning": warning,
    }


def prepare(data, items):
    writer = PdfWriter(clone_from=io.BytesIO(data))
    if any(any(widgets(p)) for p in writer.pages):
        raise FormError("Use a PDF without existing widgets for field placement.")
    buf = io.BytesIO()
    canvas = Canvas(buf)
    clear = Color(1, 1, 1, alpha=0)
    order = sorted(items, key=placement_order)
    if not order or any(not 1 <= i["page"] <= len(writer.pages) for i in order):
        raise FormError("Choose a valid page for each field.")
    for n, page in enumerate(writer.pages, 1):
        box = page.cropbox
        W, H = float(box.width), float(box.height)
        canvas.setPageSize((W, H))
        for k, item in enumerate(order, 1):
            if item["page"] != n:
                continue
            u, v, w, h = item["box"]
            if item.get("lines"):
                rows = [item["box"], *item["lines"]]
                validate_rows(rows, W, H)
                if item["type"] != "text":
                    raise FormError("Only text fields can span lines.")
                u = min(r[0] for r in rows)
                w = max(r[0] + r[2] for r in rows) - u
                h = rows[-1][1] + rows[-1][3] - v
            if w * W < 5 or h * H < 5 or u + w > 1.00001 or v + h > 1.00001:
                raise FormError(
                    "Place each field fully inside its page and at least 5 points wide and tall."
                )
            w, h = w * W, h * H
            opts = {
                "name": f"Docky {k}",
                "tooltip": item["label"],
                "x": float(box.left) + u * W,
                "y": float(box.top) - v * H - h,
                "borderWidth": 0,
                "borderColor": clear,
                "fillColor": clear,
                "textColor": black,
                "fieldFlags": "multiline" if item.get("lines") else "",
            }
            if item["type"] == "check":
                size = min(w, h)
                opts["x"] += (w - size) / 2
                opts["y"] += (h - size) / 2
                canvas.acroForm.checkbox(**opts, size=size, buttonStyle="cross")
            else:
                canvas.acroForm.textfield(
                    **opts, width=w, height=h, fontSize=min(11, h * 0.68), maxlen=1500
                )
        canvas.showPage()
    canvas.save()
    donor = PdfReader(io.BytesIO(buf.getvalue()))
    form = donor.root_object["/AcroForm"]
    placements = iter(order)
    for page in donor.pages:
        for widget, _ in widgets(page):
            item = next(placements)
            if item.get("lines"):
                widget[NameObject("/DockyRows")] = TextStringObject(
                    json.dumps([item["box"], *item["lines"]])
                )
            widget.pop("/P", None)
    writer.root_object[NameObject("/AcroForm")] = form.clone(writer)
    for page, temp in zip(writer.pages, donor.pages, strict=True):
        for widget, _ in widgets(temp):
            w = widget.clone(writer)
            w[NameObject("/P")] = page.indirect_reference
            page.setdefault(NameObject("/Annots"), ArrayObject())
            page["/Annots"].append(w.indirect_reference)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
