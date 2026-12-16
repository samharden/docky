"""DOCX interviews. Interpret named text slots only, with no expression engine."""

import base64
import hashlib
import io
import re
import zipfile
from collections import Counter
from xml.dom import minidom

from .model import Spec, resolve

MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
EDIT_CHECK_VERSION = 2
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SLOT = re.compile(r"\{\{[ \t]*([A-Za-z][A-Za-z_0-9]{0,79})[ \t]*\}\}")
PART = re.compile(r"word/(?:document|header\d*|footer\d*)\.xml")
BAD_MARKUP = re.compile(r"\{\{|\}\}|\{%|%\}|\{#|#\}")
# Keep passive formatting, internal images and document properties. The source
# must be a trusted blank document. Never open an attachment or resolve a URI.
ALLOWED = re.compile(
    r"\[Content_Types\]\.xml|_rels/\.rels|docProps/(?:app|core|custom)\.xml|"
    r"docProps/thumbnail\.(?:png|jpeg)|word/(?:[A-Za-z0-9]+\.xml|"
    r"_rels/\w+\.xml\.rels|theme/theme\d+\.xml|media/[^/]+\.(?:png|jpe?g|gif))",
    re.IGNORECASE,
)


class WordError(ValueError):
    pass


def xml(data):
    if b"\x00" in data or re.search(rb"<!DOCTYPE|<!ENTITY", data, re.IGNORECASE):
        raise WordError(
            "Use a standard UTF-8 Word document without XML declarations for external content."
        )
    return minidom.parseString(data.decode("utf-8-sig"))


def unpack(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if (
            len(entries) > 400
            or sum(e.file_size for e in entries) > 24 * 1024**2
            or len({e.filename.lower() for e in entries}) != len(entries)
        ):
            raise WordError(
                "Use a smaller DOCX with unique parts and at most 24 MB expanded."
            )
        files = {}
        for entry in entries:
            if entry.is_dir():
                continue
            name = entry.filename
            if not ALLOWED.fullmatch(name) or entry.compress_type not in (0, 8):
                raise WordError(
                    "Use a simple DOCX without macros, embedded files or custom XML."
                )
            content = archive.read(entry)
            if name.endswith(".rels"):
                with xml(content) as rels:
                    for rel in rels.documentElement.childNodes:
                        if rel.nodeType != rel.ELEMENT_NODE:
                            continue
                        target = rel.getAttribute("Target")
                        if (
                            rel.getAttribute("TargetMode").lower()
                            not in ("", "internal")
                            or ":" in target
                            or "\\" in target
                            or target.startswith("//")
                        ):
                            raise WordError(
                                "Remove external links and linked resources before sharing a Word template."
                            )
            if name.lower().endswith(".xml"):
                if re.search(
                    rb"macroEnabled|vbaProject|activeX|oleObject",
                    content,
                    re.IGNORECASE,
                ):
                    raise WordError(
                        "Use a Word document without macros or embedded objects."
                    )
                if not PART.fullmatch(name):
                    with xml(content) as meta:
                        if (
                            name == "[Content_Types].xml"
                            and b"wordprocessingml.document.main+xml" not in content
                        ):
                            raise WordError("Use a standard .docx file.")
                        if name.startswith("word/") and (
                            BAD_MARKUP.search(content.decode("utf-8"))
                            or any(
                                meta.getElementsByTagNameNS(W, tag)
                                for tag in ("instrText", "fldSimple", "comment")
                            )
                        ):
                            raise WordError(
                                "Remove comments, Word fields and placeholders outside the body, headers and footers."
                            )
            files[name] = content
        if (
            not {"word/document.xml", "[Content_Types].xml", "_rels/.rels"}
            <= files.keys()
        ):
            raise WordError("Select a standard .docx template.")
        return files


def walk(files, replacements=None):
    """Read paragraph text, optionally replacing slots across styled runs in place."""
    paragraphs = []
    parts = sorted(k for k in files if PART.fullmatch(k))
    for name in parts:
        with xml(files[name]) as doc:
            if any(
                doc.getElementsByTagNameNS(W, tag)
                for tag in (
                    "instrText",
                    "fldSimple",
                    "fldChar",
                    "del",
                    "ins",
                    "txbxContent",
                    "altChunk",
                    "object",
                    "vanish",
                    "webHidden",
                    "sdt",
                )
            ):
                raise WordError(
                    "Remove tracked changes, hidden text, text boxes, content controls and Word field codes."
                )
            for p in doc.getElementsByTagNameNS(W, "p"):
                runs = p.getElementsByTagNameNS(W, "t")
                texts = [
                    "".join(c.data for c in node.childNodes if c.nodeType in (3, 4))
                    for node in runs
                ]
                line = "".join(texts)
                paragraphs.append(line)
                if replacements is None:
                    continue
                # Apply edits backwards so offsets into the original text stay valid.
                i = len(runs) - 1
                end = len(line)
                for match in reversed(list(SLOT.finditer(line))):
                    while i >= 0:
                        begin = end - len(texts[i])
                        if begin < match.end() and end > match.start():
                            value = (
                                replacements[match[1]] if begin <= match.start() else ""
                            )
                            texts[i] = (
                                texts[i][: max(0, match.start() - begin)]
                                + value
                                + texts[i][max(0, match.end() - begin) :]
                            )
                            node = runs[i]
                            node.setAttribute("xml:space", "preserve")
                            while node.firstChild:
                                node.removeChild(node.firstChild)
                            node.appendChild(doc.createTextNode(texts[i]))
                        if begin <= match.start():
                            end = begin + len(texts[i])
                            break
                        end, i = begin, i - 1
            if replacements is not None:
                files[name] = doc.toxml(encoding="utf-8")
    return "\n".join(paragraphs)


def _w_attr(el, name):
    if el is None:
        return None
    return el.getAttributeNS(W, name) or el.getAttribute("w:" + name) or el.getAttribute(name) or None


def _direct_child(el, local_name):
    for child in el.childNodes:
        if child.nodeType == child.ELEMENT_NODE and child.namespaceURI == W and child.localName == local_name:
            return child
    return None


def _bool_prop(rpr, tag):
    if rpr is None:
        return False
    el = _direct_child(rpr, tag)
    if el is None:
        return False
    val = (_w_attr(el, "val") or "").lower()
    return val not in ("0", "false", "none")


def _numbering_map(files):
    mapping = {}
    raw = files.get("word/numbering.xml")
    if not raw:
        return mapping
    with xml(raw) as doc:
        abstract = {}
        for abs_el in doc.getElementsByTagNameNS(W, "abstractNum"):
            aid = _w_attr(abs_el, "abstractNumId")
            if aid is None:
                continue
            kind = "number"
            for lvl in abs_el.getElementsByTagNameNS(W, "lvl"):
                if (_w_attr(lvl, "ilvl") or "0") != "0":
                    continue
                fmt = (_w_attr(_direct_child(lvl, "numFmt"), "val") or "").lower()
                if fmt == "bullet":
                    kind = "bullet"
                break
            abstract[aid] = kind
        for num in doc.getElementsByTagNameNS(W, "num"):
            nid = _w_attr(num, "numId")
            aid = _w_attr(_direct_child(num, "abstractNumId"), "val")
            if nid and aid in abstract:
                mapping[nid] = abstract[aid]
    return mapping


def _marks_at(bounds, index):
    for s, e, m in bounds:
        if s <= index < e:
            return m
    return {}


def _push_text(runs, chunk, m):
    if not chunk:
        return
    keys = ("bold", "italic", "underline", "font", "size")
    if (
        runs
        and "text" in runs[-1]
        and {k: runs[-1].get(k) for k in keys} == {k: m.get(k) for k in keys}
    ):
        runs[-1]["text"] += chunk
    else:
        runs.append({"text": chunk, **m})


def extract_layout(files):
    layout = {}
    if "word/document.xml" in files:
        with xml(files["word/document.xml"]) as doc:
            sect = doc.getElementsByTagNameNS(W, "sectPr")
            if sect:
                pgmar = _direct_child(sect[-1], "pgMar")
                if pgmar is not None:
                    for side in ("left", "right"):
                        raw = _w_attr(pgmar, side)
                        if raw and raw.isdigit():
                            val = round(int(raw) / 1440, 3)
                            if 0.5 <= val <= 2.5:
                                layout[side] = val
    if "word/styles.xml" in files:
        with xml(files["word/styles.xml"]) as styles:
            defs = styles.getElementsByTagNameNS(W, "docDefaults")
            if defs:
                rpr_def = _direct_child(defs[0], "rPrDefault")
                rpr = _direct_child(rpr_def, "rPr") if rpr_def is not None else None
                rfonts = _direct_child(rpr, "rFonts") if rpr is not None else None
                font = _w_attr(rfonts, "ascii") or _w_attr(rfonts, "hAnsi")
                if font:
                    layout["font"] = font
    return layout


def extract_blocks(files):
    """Extract lightweight display blocks preserving headings, alignment, lists, indents and inline styles."""
    numbering = _numbering_map(files)
    blocks = []
    parts = sorted(k for k in files if PART.fullmatch(k))
    for name in parts:
        with xml(files[name]) as doc:
            for p in doc.getElementsByTagNameNS(W, "p"):
                ppr = _direct_child(p, "pPr")
                block = {}
                if ppr is not None:
                    style = (_w_attr(_direct_child(ppr, "pStyle"), "val") or "").lower()
                    if style in ("heading1", "heading 1", "title"):
                        block["kind"] = "heading1"
                    elif style in ("heading2", "heading 2", "subtitle"):
                        block["kind"] = "heading2"
                    jc = (_w_attr(_direct_child(ppr, "jc"), "val") or "").lower()
                    if jc == "center":
                        block["align"] = "center"
                    elif jc in ("right", "end"):
                        block["align"] = "right"
                    numpr = _direct_child(ppr, "numPr")
                    if numpr is not None:
                        nid = _w_attr(_direct_child(numpr, "numId"), "val")
                        if nid and nid != "0":
                            block["list"] = numbering.get(nid, "bullet")
                    ind = _direct_child(ppr, "ind")
                    if ind is not None and "list" not in block:
                        left_tw = _w_attr(ind, "left") or _w_attr(ind, "start")
                        right_tw = _w_attr(ind, "right") or _w_attr(ind, "end")
                        first_tw = _w_attr(ind, "firstLine")
                        hang_tw = _w_attr(ind, "hanging")
                        if left_tw and left_tw.isdigit() and int(left_tw) > 0:
                            block["indentLeft"] = min(4.0, round(int(left_tw) / 1440, 3))
                        if right_tw and right_tw.isdigit() and int(right_tw) > 0:
                            block["indentRight"] = min(4.0, round(int(right_tw) / 1440, 3))
                        if first_tw and first_tw.isdigit() and int(first_tw) > 0:
                            block["firstLineIndent"] = min(3.0, round(int(first_tw) / 1440, 3))
                        elif hang_tw and hang_tw.isdigit() and int(hang_tw) > 0:
                            block["firstLineIndent"] = -min(3.0, round(int(hang_tw) / 1440, 3))
                segments = []
                for child in p.childNodes:
                    if child.nodeType != child.ELEMENT_NODE or child.namespaceURI != W or child.localName != "r":
                        continue
                    rpr = _direct_child(child, "rPr")
                    marks = {}
                    if _bool_prop(rpr, "b"):
                        marks["bold"] = True
                    if _bool_prop(rpr, "i"):
                        marks["italic"] = True
                    if _bool_prop(rpr, "u"):
                        marks["underline"] = True
                    if rpr is not None:
                        rfonts = _direct_child(rpr, "rFonts")
                        font = _w_attr(rfonts, "ascii") or _w_attr(rfonts, "hAnsi")
                        if font:
                            marks["font"] = font
                        sz = _w_attr(_direct_child(rpr, "sz"), "val")
                        if sz and sz.isdigit():
                            pt = round(int(sz) / 2)
                            if 8 <= pt <= 48:
                                marks["size"] = pt
                    text_parts = []
                    for node in child.childNodes:
                        if node.nodeType != node.ELEMENT_NODE or node.namespaceURI != W:
                            continue
                        if node.localName == "t":
                            text_parts.append(
                                "".join(
                                    c.data
                                    for c in node.childNodes
                                    if c.nodeType in (3, 4)
                                )
                            )
                        elif node.localName == "tab":
                            text_parts.append("\t")
                        elif node.localName == "br":
                            bt = (_w_attr(node, "type") or "").lower()
                            if (not bt or bt == "textwrapping") and not _w_attr(
                                node, "clear"
                            ):
                                text_parts.append("\n")
                    text = "".join(text_parts)
                    if text:
                        segments.append((text, marks))
                line = "".join(t for t, _ in segments)
                bounds = []
                pos = 0
                for seg_text, seg_marks in segments:
                    bounds.append((pos, pos + len(seg_text), seg_marks))
                    pos += len(seg_text)

                runs = []
                cursor = 0
                for match in SLOT.finditer(line):
                    if match.start() > cursor:
                        for s, e, m in bounds:
                            a, b = max(cursor, s), min(match.start(), e)
                            if b > a:
                                _push_text(runs, line[a:b], m)
                    runs.append({"field": match[1], **_marks_at(bounds, match.start())})
                    cursor = match.end()
                if cursor < len(line):
                    for s, e, m in bounds:
                        a, b = max(cursor, s), min(len(line), e)
                        if b > a:
                            _push_text(runs, line[a:b], m)
                block["runs"] = runs
                blocks.append(block)
    return blocks


def _check_paragraph_editable(p, reasons, numbering=None):
    ppr = _direct_child(p, "pPr")
    if ppr is not None:
        if _direct_child(ppr, "framePr") is not None:
            reasons.append("Positioned text frames")
        if _direct_child(ppr, "sectPr") is not None:
            reasons.append("Multiple page sections")
        numpr = _direct_child(ppr, "numPr")
        if numpr is not None:
            ilvl_raw = _w_attr(_direct_child(numpr, "ilvl"), "val")
            if ilvl_raw is not None and (not ilvl_raw.isdigit() or int(ilvl_raw) > 0):
                reasons.append("Multi-level nested lists")
            nid = _w_attr(_direct_child(numpr, "numId"), "val")
            if nid and nid != "0" and numbering is not None and nid not in numbering:
                reasons.append("Unsupported list numbering")

    for tag in ("drawing", "pict"):
        if p.getElementsByTagNameNS(W, tag):
            reasons.append("Embedded images or graphics")
    if p.getElementsByTagNameNS(W, "hyperlink"):
        reasons.append("Hyperlinks")
    if p.getElementsByTagNameNS(W, "footnoteReference") or p.getElementsByTagNameNS(
        W, "endnoteReference"
    ):
        reasons.append("Footnotes or endnotes")
    if p.getElementsByTagNameNS(W, "smartTag") or p.getElementsByTagNameNS(
        W, "customXml"
    ):
        reasons.append("Custom XML or smart tags")
    for br in p.getElementsByTagNameNS(W, "br"):
        bt = (_w_attr(br, "type") or "").lower()
        if bt in ("page", "column"):
            reasons.append("Manual page breaks")
        elif bt and bt != "textwrapping":
            reasons.append(f"Unsupported break type ({bt})")
        if _w_attr(br, "clear"):
            reasons.append("Text-wrapping object breaks")
    for el in p.getElementsByTagName("*"):
        if el.localName in ("oMath", "oMathPara"):
            reasons.append("Equations")
            break
        if el.localName == "AlternateContent":
            reasons.append("Embedded shapes or graphics")
            break

    allowed_p_children = {
        "pPr",
        "r",
        "proofErr",
        "bookmarkStart",
        "bookmarkEnd",
        "permStart",
        "permEnd",
    }
    allowed_r_children = {"rPr", "t", "tab", "br", "lastRenderedPageBreak"}
    for child in p.childNodes:
        if child.nodeType != child.ELEMENT_NODE:
            continue
        if child.namespaceURI != W:
            if child.localName not in ("oMath", "oMathPara", "AlternateContent"):
                reasons.append(f"Unsupported Word layout element ({child.localName})")
            continue
        if child.localName not in allowed_p_children:
            if child.localName not in (
                "hyperlink",
                "smartTag",
                "customXml",
            ):
                reasons.append(f"Unsupported paragraph element ({child.localName})")
            continue
        if child.localName == "r":
            for r_child in child.childNodes:
                if r_child.nodeType != r_child.ELEMENT_NODE:
                    continue
                if r_child.namespaceURI != W:
                    if r_child.localName not in (
                        "oMath",
                        "oMathPara",
                        "AlternateContent",
                    ):
                        reasons.append(
                            f"Unsupported Word layout element ({r_child.localName})"
                        )
                    continue
                if r_child.localName not in allowed_r_children and r_child.localName not in (
                    "drawing",
                    "pict",
                    "footnoteReference",
                    "endnoteReference",
                ):
                    reasons.append(f"Unsupported run element ({r_child.localName})")


def check_editable(files):
    """Conservatively verify whether Docky's lightweight editor can edit this DOCX faithfully.

    Aligned with parseWordForEditing() in web/src/word.ts. If fidelity is uncertain,
    returns (False, reasons) so mapping, filling, downloads and named copies remain
    available while in-place replacement is blocked.
    """
    reasons = []
    lower_parts = {k.lower() for k in files}
    if "word/footnotes.xml" in lower_parts or "word/endnotes.xml" in lower_parts:
        reasons.append("Footnotes or endnotes")
    if "word/comments.xml" in lower_parts:
        reasons.append("Comments")
    raw_doc = files.get("word/document.xml")
    if not raw_doc:
        return False, ["Unsupported Word layout element (missing document)"]
    numbering = _numbering_map(files)
    with xml(raw_doc) as doc:
        bodies = doc.getElementsByTagNameNS(W, "body")
        if not bodies:
            return False, ["Unsupported Word layout element (missing body)"]
        body = bodies[0]
        seen_sect = False
        for child in body.childNodes:
            if child.nodeType != child.ELEMENT_NODE:
                continue
            if child.namespaceURI != W:
                reasons.append(f"Unsupported Word layout element ({child.localName})")
                continue
            if child.localName == "sectPr":
                if seen_sect:
                    reasons.append("Multiple page sections")
                seen_sect = True
                cols = _direct_child(child, "cols")
                if cols is not None:
                    num = _w_attr(cols, "num")
                    col_children = [
                        c
                        for c in cols.childNodes
                        if c.nodeType == c.ELEMENT_NODE
                        and c.namespaceURI == W
                        and c.localName == "col"
                    ]
                    if (
                        (num is not None and (not num.isdigit() or int(num) > 1))
                        or len(col_children) > 1
                    ):
                        reasons.append("Multi-column page layout")
                continue
            if child.localName in ("bookmarkStart", "bookmarkEnd"):
                continue
            if child.localName == "p":
                _check_paragraph_editable(child, reasons, numbering)
                continue
            if child.localName == "tbl":
                nested = bool(child.getElementsByTagNameNS(W, "tbl"))
                merged = bool(
                    child.getElementsByTagNameNS(W, "gridSpan")
                    or child.getElementsByTagNameNS(W, "vMerge")
                    or child.getElementsByTagNameNS(W, "hMerge")
                )
                tblpr = _direct_child(child, "tblPr")
                floating = tblpr is not None and _direct_child(tblpr, "tblpPr") is not None
                complex_inner = bool(
                    child.getElementsByTagNameNS(W, "drawing")
                    or child.getElementsByTagNameNS(W, "pict")
                    or child.getElementsByTagNameNS(W, "hyperlink")
                    or child.getElementsByTagNameNS(W, "footnoteReference")
                    or child.getElementsByTagNameNS(W, "endnoteReference")
                    or child.getElementsByTagNameNS(W, "smartTag")
                    or child.getElementsByTagNameNS(W, "customXml")
                )
                if not complex_inner:
                    for el in child.getElementsByTagName("*"):
                        if el.localName in ("oMath", "oMathPara", "AlternateContent"):
                            complex_inner = True
                            break
                unknown_tbl_child = any(
                    c.nodeType == c.ELEMENT_NODE
                    and (
                        c.namespaceURI != W
                        or c.localName
                        not in ("tblPr", "tblGrid", "tr", "bookmarkStart", "bookmarkEnd")
                    )
                    for c in child.childNodes
                )
                if nested or merged or floating or complex_inner or unknown_tbl_child:
                    reasons.append(
                        "Complex tables (merged cells, nested tables, or embedded graphics)"
                    )
                continue
            reasons.append(f"Unsupported Word layout element ({child.localName})")
    unique_reasons = list(dict.fromkeys(reasons))
    return (len(unique_reasons) == 0), unique_reasons


def inspect(data):
    files = unpack(data)
    text = walk(files)
    counts = Counter(SLOT.findall(text))
    if not counts or BAD_MARKUP.search(SLOT.sub("", text)):
        raise WordError(
            "Use simple placeholders like {{ full_name }}. Expressions and loops are unsupported."
        )
    if len(counts) > 200 or counts.total() > 2000 or len(text) > 300000:
        raise WordError(
            "Use at most 200 names, 2,000 placeholders and 300,000 characters."
        )
    fields = []
    for i, (name, n) in enumerate(counts.items()):
        label = re.sub(r"[_ ]+", " ", name).strip()
        fields.append(
            {
                "id": f"f{i}",
                "type": "text",
                "name": name,
                "label": label[0].upper() + label[1:],
                "page": 1,
                "locations": [{"page": 1} for _ in range(n)],
                "near": "",
                "exports": [],
            }
        )
    layout = extract_layout(files)
    editable, edit_reasons = check_editable(files)
    return {
        "word": True,
        "wordText": text,
        "wordBlocks": extract_blocks(files),
        **({"wordLayout": layout} if layout else {}),
        "wordEditable": editable,
        "wordEditReasons": edit_reasons,
        "wordEditCheckVersion": EDIT_CHECK_VERSION,
        "hash": hashlib.sha256(data).hexdigest(),
        "fields": fields,
        "pages": [counts.total()],
    }


def assemble(data, info, spec, answers, expected=None, preview=False):
    stored = resolve(spec, answers, partial=preview, info=info)
    values = {f["name"]: stored[f["id"]] for f in info["fields"]}
    text = SLOT.sub(lambda match: values[match[1]], info["wordText"])
    if preview:
        return {"text": text, "values": values, "overflow": []}
    files = unpack(data)
    walk(files, values)
    if walk(files) != text:
        raise WordError(
            "The Word output did not match the interview. Check the template."
        )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    issues = []
    if expected is not None:
        for f in info["fields"]:
            fid = f["id"]
            if stored[fid] != expected.get(fid, ""):
                issues.append(
                    {
                        "id": fid,
                        "field": f["name"],
                        "page": 1,
                        "question": spec.bindings[fid].question,
                        "expected": expected.get(fid, ""),
                        "actual": stored[fid],
                        "reason": "Unexpected Word value",
                        "suggestion": "",
                    }
                )
    # Keep the existing binary output envelope and encrypted column contexts.
    return {
        "pdf": base64.b64encode(buf.getvalue()).decode(),
        "stored": stored,
        "issues": issues,
    }


def run(req, data):
    op = req["op"]
    if op == "inspect":
        return inspect(data)
    if op == "page":
        if req["page"] != 1:
            raise WordError("Word uses one flowing preview.")
        return {"text": walk(unpack(data))}
    info, spec = req["info"], Spec.model_validate(req["spec"])
    if op == "tests":
        return {
            "cases": [
                {
                    "name": case["name"],
                    "answers": case["answers"],
                    **assemble(data, info, spec, case["answers"], case["expected"]),
                }
                for case in req["examples"]
            ]
        }
    if op not in ("preview", "render"):
        raise WordError("This operation requires a PDF.")
    return assemble(data, info, spec, req["answers"], preview=op == "preview")
