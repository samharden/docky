// Keep the DOCX and the completed document in the browser. Only simple names,
// never expressions or scripts, are evaluated. Preserve the uploaded run styles.
import { strToU8, strFromU8, unzipSync, zipSync, type Unzipped } from "fflate";

const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
const XML_NS = "http://www.w3.org/XML/1998/namespace";
const PKG_CT =
  "http://schemas.openxmlformats.org/package/2006/content-types";
const PKG_RELS =
  "http://schemas.openxmlformats.org/package/2006/relationships";
const STYLES_REL =
  "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles";
const NUMBERING_REL =
  "http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering";
const xmlHeader = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';

export const PLACEHOLDER_NAME_RE = /^[a-zA-Z][a-zA-Z_0-9]{0,79}$/;
export const PLACEHOLDER_MARKER_RE =
  /\{\{[ \t]*([a-zA-Z][a-zA-Z_0-9]{0,79})[ \t]*\}\}/g;
export const BAD_MARKUP_RE = /\{\{|\}\}|\{%|%\}|\{#|#\}/;

const ALLOWED_PART =
  /^(\[Content_Types\]\.xml|_rels\/\.rels|docProps\/(?:app|core|custom)\.xml|docProps\/thumbnail\.(?:png|jpeg)|word\/(?:[A-Za-z0-9]+\.xml|_rels\/\w+\.xml\.rels|theme\/theme\d+\.xml|media\/[^/]+\.(?:png|jpe?g|gif)))$/i;

const DISALLOWED_W_TAGS = [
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
];

const asXml = (s: string) =>
  s
    .replace(/[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]/g, "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");

const invalid = "Use a standard, unprotected .docx template.";
export const wordMime =
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

export type WordMarks = {
  bold?: boolean;
  italic?: boolean;
  underline?: boolean;
  font?: string;
  size?: number;
};

export type WordInline =
  | { type: "text"; text: string; marks?: WordMarks }
  | { type: "field"; name: string; marks?: WordMarks };

export type WordParagraphBlock = {
  type: "paragraph";
  kind: "paragraph" | "heading1" | "heading2";
  align?: "left" | "center" | "right";
  list?: "bullet" | "number" | null;
  listNumId?: string;
  indentLeft?: number;
  indentRight?: number;
  firstLineIndent?: number;
  inlines: WordInline[];
  origXml?: string;
  origFingerprint?: string;
};

export type WordPreservedBlock = {
  type: "preserved";
  label: string;
  previewText: string;
  xml: string;
  fields: string[];
};

export type WordDocBlock = WordParagraphBlock | WordPreservedBlock;

export type WordPageMargins = {
  left: number;
  right: number;
};

export type WordDocModel = {
  blocks: WordDocBlock[];
  margins?: WordPageMargins;
  defaultFont?: string;
  preservedPartFields?: { part: string; fields: string[] }[];
  baseFiles?: Unzipped;
  sectPrXml?: string;
  docAttrs?: string;
};

export type ParsedWordResult =
  | {
      editable: true;
      doc: WordDocModel;
      warnings: string[];
    }
  | {
      editable: false;
      reasons: string[];
      simplified: WordDocModel;
      fields: string[];
    };

export function validPlaceholderName(name: string): boolean {
  return PLACEHOLDER_NAME_RE.test(name);
}

export function suggestPlaceholderName(
  label: string,
  existing?: Set<string>,
): string {
  let slug = label
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  if (!slug || !/^[a-z]/.test(slug)) slug = "field_" + (slug || "1");
  slug = slug.slice(0, 72);
  if (!existing || !existing.has(slug)) return slug;
  for (let i = 2; i < 1000; i++) {
    const candidate = slug.slice(0, 79 - String(i).length - 1) + "_" + i;
    if (!existing.has(candidate)) return candidate;
  }
  return slug;
}

export function labelFromPlaceholder(name: string): string {
  const cleaned = name.replace(/[_ ]+/g, " ").trim();
  return cleaned ? cleaned[0].toUpperCase() + cleaned.slice(1) : name;
}

function cleanMarks(m?: WordMarks): WordMarks | undefined {
  if (!m) return undefined;
  const out: WordMarks = {};
  if (m.bold) out.bold = true;
  if (m.italic) out.italic = true;
  if (m.underline) out.underline = true;
  if (m.font && m.font.trim()) out.font = m.font.trim();
  if (typeof m.size === "number" && Number.isFinite(m.size) && m.size >= 8 && m.size <= 48) {
    out.size = Math.round(m.size);
  }
  return Object.keys(out).length ? out : undefined;
}

function marksEqual(a?: WordMarks, b?: WordMarks): boolean {
  return (
    !!a?.bold === !!b?.bold &&
    !!a?.italic === !!b?.italic &&
    !!a?.underline === !!b?.underline &&
    (a?.font ?? "") === (b?.font ?? "") &&
    (a?.size ?? 0) === (b?.size ?? 0)
  );
}

function roundIn(v?: number | null): number {
  if (typeof v !== "number" || !Number.isFinite(v)) return 0;
  return Math.round(v * 1000) / 1000;
}

export function fingerprintBlock(block: WordParagraphBlock): string {
  return JSON.stringify({
    kind: block.kind,
    align: block.align ?? "left",
    list: block.list ?? null,
    ln: block.listNumId ?? null,
    il: roundIn(block.indentLeft),
    ir: roundIn(block.indentRight),
    fl: roundIn(block.firstLineIndent),
    inlines: block.inlines.map((i) =>
      i.type === "field"
        ? { f: i.name, m: cleanMarks(i.marks) }
        : { t: i.text, m: cleanMarks(i.marks) },
    ),
  });
}

function parseXml(bytes: Uint8Array) {
  const src = strFromU8(bytes).replace(/^\uFEFF/, "");
  if (/<!DOCTYPE|<!ENTITY|\x00/i.test(src)) throw Error(invalid);
  const doc = new DOMParser().parseFromString(src, "application/xml");
  if (doc.querySelector("parsererror")) throw Error(invalid);
  return doc;
}

export function unpackWord(bytes: Uint8Array, strictAllowed = false): Unzipped {
  let total = 0;
  const names = new Set<string>();
  const files = unzipSync(bytes, {
    filter(entry) {
      total += entry.originalSize;
      const path = entry.name.toLowerCase();
      if (
        names.has(path) ||
        names.size >= 400 ||
        total > 24 * 1024 * 1024 ||
        /(^\/|\\|\.\.\/|:|vbaproject|activex|embeddings\/|\.bin$|^__proto__$)/.test(
          path,
        )
      )
        throw Error("Use a smaller DOCX without macros or embedded files.");
      if (strictAllowed && !entry.name.endsWith("/") && !ALLOWED_PART.test(entry.name))
        throw Error(
          "Use a simple DOCX without macros, embedded files or custom XML.",
        );
      names.add(path);
      return !path.endsWith("/");
    },
  });
  if (
    !files["[Content_Types].xml"] ||
    !files["_rels/.rels"] ||
    !files["word/document.xml"]
  )
    throw Error(invalid);
  for (const [name, data] of Object.entries(files)) {
    if (/\.rels$/i.test(name)) {
      for (const rel of Array.from(parseXml(data).documentElement.children)) {
        const mode = rel.getAttribute("TargetMode")?.toLowerCase() ?? "";
        const target = rel.getAttribute("Target") || "";
        if (
          (mode !== "" && mode !== "internal") ||
          /^(?:[a-z]+:|\/\/|\\)/i.test(target) ||
          target.includes(":") ||
          target.includes("\\")
        )
          throw Error(
            "Remove external links and linked resources before importing.",
          );
      }
    }
    if (name.toLowerCase().endsWith(".xml")) {
      const text = strFromU8(data);
      if (/macroenabled|vbaproject|activex|oleobject/i.test(text))
        throw Error(
          "Use a Word document without macros or embedded objects.",
        );
      if (!/^word\/(document|header\d*|footer\d*)\.xml$/.test(name)) {
        const meta = parseXml(data);
        if (
          name === "[Content_Types].xml" &&
          !text.includes("wordprocessingml.document.main+xml")
        )
          throw Error(invalid);
        if (
          name.startsWith("word/") &&
          (BAD_MARKUP_RE.test(text) ||
            ["instrText", "fldSimple", "comment"].some(
              (tag) => meta.getElementsByTagNameNS(W, tag).length > 0,
            ))
        )
          throw Error(
            "Remove comments, Word fields and placeholders outside the body, headers and footers.",
          );
      }
    }
  }
  return files;
}

export function openWord(bytes: Uint8Array) {
  return readTemplate(unpackWord(bytes, false));
}

export function createWord(body: string) {
  const paragraphs = body
    .split(/\r?\n/)
    .map(
      (line) =>
        '<w:p><w:r><w:t xml:space="preserve">' +
        asXml(line) +
        "</w:t></w:r></w:p>",
    )
    .join("");
  return readTemplate({
    "[Content_Types].xml": strToU8(
      xmlHeader +
        '<Types xmlns="' +
        PKG_CT +
        '">' +
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
        '<Default Extension="xml" ContentType="application/xml"/>' +
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
    ),
    "_rels/.rels": strToU8(
      xmlHeader +
        '<Relationships xmlns="' +
        PKG_RELS +
        '">' +
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
    ),
    "word/document.xml": strToU8(
      xmlHeader +
        '<w:document xmlns:w="' +
        W +
        '"><w:body>' +
        paragraphs +
        "<w:sectPr/></w:body></w:document>",
    ),
  });
}

function readTemplate(files: Unzipped) {
  const parts = Object.keys(files)
    .filter((n) => /^word\/(document|header\d*|footer\d*)\.xml$/.test(n))
    .sort();
  const keys = new Set<string>();
  const paragraphs: string[] = [];
  let occurrences = 0;
  function process(part: string, answers?: Map<string, string>) {
    const doc = parseXml(files[part]);
    if (
      DISALLOWED_W_TAGS.some(
        (name) => doc.getElementsByTagNameNS(W, name).length,
      )
    )
      throw Error(
        "Remove Word fields, tracked changes, text boxes and embedded content first.",
      );
    for (const p of Array.from(doc.getElementsByTagNameNS(W, "p"))) {
      const runs = Array.from(p.getElementsByTagNameNS(W, "t"));
      const text = runs.map((r) => r.textContent ?? "").join("");
      if (BAD_MARKUP_RE.test(text.replace(PLACEHOLDER_MARKER_RE, "")))
        throw Error(
          "Use simple fields such as {{ first_name }}. Expressions and loops are unsupported.",
        );
      const matches = Array.from(text.matchAll(PLACEHOLDER_MARKER_RE));
      if (!answers) {
        if (paragraphs.length < 500) paragraphs.push(text);
        occurrences += matches.length;
        if (occurrences > 2000) throw Error("Use up to 2,000 placeholders.");
        for (const match of matches) keys.add(match[1]);
        if (keys.size > 200) throw Error("Use up to 200 unique fields.");
        continue;
      }
      // Word frequently splits one placeholder over several styled text runs.
      // Change only the matched ranges, from right to left to keep offsets valid.
      let end = text.length;
      let i = runs.length - 1;
      for (const match of matches.reverse()) {
        const start = match.index;
        const stop = start + match[0].length;
        while (i >= 0) {
          const node = runs[i];
          const value = node.textContent ?? "";
          const begin = end - value.length;
          if (begin < stop && end > start) {
            const replacement =
              begin <= start ? (answers.get(match[1]) ?? "") : "";
            node.setAttributeNS(XML_NS, "xml:space", "preserve");
            node.textContent =
              value.slice(0, Math.max(0, start - begin)) +
              replacement +
              value.slice(Math.max(0, stop - begin));
          }
          if (begin <= start) {
            end = begin + (node.textContent?.length ?? 0);
            break;
          }
          end = begin;
          i--;
        }
      }
    }
    return strToU8(new XMLSerializer().serializeToString(doc));
  }
  for (const part of parts) process(part);
  if (!keys.size)
    throw Error("Add at least one field such as {{ first_name }}.");
  return {
    keys: [...keys],
    preview: (answers: Map<string, string>) =>
      paragraphs
        .map((p) =>
          p.replace(PLACEHOLDER_MARKER_RE, (m, name) => answers.get(name) || m),
        )
        .join("\n"),
    blob(answers?: Map<string, string>) {
      const filled = { ...files };
      if (answers)
        for (const part of parts) filled[part] = process(part, answers);
      return new Blob([new Uint8Array(zipSync(filled))], {
        type: wordMime,
      });
    },
    download(answers?: Map<string, string>) {
      const blob = this.blob(answers);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = answers ? "assembled.docx" : "template.docx";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    },
  };
}

export function plainTextToWordDoc(text: string): WordDocModel {
  const lines = text === "" ? [""] : text.split(/\r?\n/);
  return {
    blocks: lines.map((line) => ({
      type: "paragraph",
      kind: "paragraph",
      align: "left",
      list: null,
      inlines: splitTextToInlines(line),
    })),
  };
}

export function splitTextToInlines(
  text: string,
  marks?: WordMarks,
): WordInline[] {
  const clean = cleanMarks(marks);
  const inlines: WordInline[] = [];
  let cursor = 0;
  for (const match of text.matchAll(PLACEHOLDER_MARKER_RE)) {
    const idx = match.index ?? 0;
    if (idx > cursor) {
      inlines.push({
        type: "text",
        text: text.slice(cursor, idx),
        ...(clean ? { marks: clean } : {}),
      });
    }
    inlines.push({
      type: "field",
      name: match[1],
      ...(clean ? { marks: clean } : {}),
    });
    cursor = idx + match[0].length;
  }
  if (cursor < text.length) {
    inlines.push({
      type: "text",
      text: text.slice(cursor),
      ...(clean ? { marks: clean } : {}),
    });
  }
  return inlines;
}

function wAttr(el: Element | null | undefined, name: string): string | null {
  if (!el) return null;
  return el.getAttributeNS(W, name) ?? el.getAttribute("w:" + name) ?? el.getAttribute(name);
}

function directChild(el: Element, localName: string): Element | undefined {
  for (const child of Array.from(el.children)) {
    if (child.localName === localName && child.namespaceURI === W) return child;
  }
  return undefined;
}

function boolProp(rPr: Element | undefined, tag: string): boolean {
  if (!rPr) return false;
  const el = directChild(rPr, tag);
  if (!el) return false;
  const val = wAttr(el, "val")?.toLowerCase();
  return val !== "0" && val !== "false" && val !== "none";
}

function readNumberingMap(files: Unzipped): Map<string, "bullet" | "number"> {
  const map = new Map<string, "bullet" | "number">();
  const raw = files["word/numbering.xml"];
  if (!raw) return map;
  const doc = parseXml(raw);
  const abstractKind = new Map<string, "bullet" | "number">();
  for (const abs of Array.from(doc.getElementsByTagNameNS(W, "abstractNum"))) {
    const id = wAttr(abs, "abstractNumId");
    if (!id) continue;
    let kind: "bullet" | "number" = "number";
    for (const lvl of Array.from(abs.getElementsByTagNameNS(W, "lvl"))) {
      if ((wAttr(lvl, "ilvl") ?? "0") !== "0") continue;
      const fmt = wAttr(directChild(lvl, "numFmt"), "val")?.toLowerCase();
      if (fmt === "bullet") kind = "bullet";
      break;
    }
    abstractKind.set(id, kind);
  }
  for (const num of Array.from(doc.getElementsByTagNameNS(W, "num"))) {
    const numId = wAttr(num, "numId");
    const absId = wAttr(directChild(num, "abstractNumId"), "val");
    if (numId && absId && abstractKind.has(absId)) {
      map.set(numId, abstractKind.get(absId)!);
    }
  }
  return map;
}

function parseParagraphElement(
  p: Element,
  numbering: Map<string, "bullet" | "number">,
  reasons: string[],
): WordParagraphBlock {
  const pPr = directChild(p, "pPr");
  let kind: "paragraph" | "heading1" | "heading2" = "paragraph";
  let align: "left" | "center" | "right" = "left";
  let list: "bullet" | "number" | null = null;
  let listNumId: string | undefined;
  let indentLeft = 0;
  let indentRight = 0;
  let firstLineIndent = 0;

  if (pPr) {
    const style = wAttr(directChild(pPr, "pStyle"), "val")?.toLowerCase() ?? "";
    if (style === "heading1" || style === "heading 1" || style === "title")
      kind = "heading1";
    else if (
      style === "heading2" ||
      style === "heading 2" ||
      style === "subtitle"
    )
      kind = "heading2";

    const jc = wAttr(directChild(pPr, "jc"), "val")?.toLowerCase();
    if (jc === "center") align = "center";
    else if (jc === "right" || jc === "end") align = "right";

    const numPr = directChild(pPr, "numPr");
    if (numPr) {
      const ilvlRaw = wAttr(directChild(numPr, "ilvl"), "val");
      const ilvl = Number(ilvlRaw ?? "0");
      const numId = wAttr(directChild(numPr, "numId"), "val");
      if (ilvlRaw !== null && (!/^\d+$/.test(ilvlRaw) || ilvl > 0)) {
        reasons.push("Multi-level nested lists");
      }
      if (numId && numId !== "0") {
        if (!numbering.has(numId)) {
          reasons.push("Unsupported list numbering");
          list = "bullet";
        } else {
          list = numbering.get(numId)!;
          if (/^\d+$/.test(numId)) listNumId = numId;
        }
      }
    }
    const ind = directChild(pPr, "ind");
    if (ind && !list) {
      const leftTw = Number(wAttr(ind, "left") ?? wAttr(ind, "start") ?? "0");
      const rightTw = Number(wAttr(ind, "right") ?? wAttr(ind, "end") ?? "0");
      const firstTw = Number(wAttr(ind, "firstLine") ?? "0");
      const hangTw = Number(wAttr(ind, "hanging") ?? "0");
      if (Number.isFinite(leftTw) && leftTw > 0)
        indentLeft = Math.min(4, roundIn(leftTw / 1440));
      if (Number.isFinite(rightTw) && rightTw > 0)
        indentRight = Math.min(4, roundIn(rightTw / 1440));
      if (Number.isFinite(firstTw) && firstTw > 0)
        firstLineIndent = Math.min(3, roundIn(firstTw / 1440));
      else if (Number.isFinite(hangTw) && hangTw > 0)
        firstLineIndent = -Math.min(3, roundIn(hangTw / 1440));
    }
    if (directChild(pPr, "framePr")) reasons.push("Positioned text frames");
    if (directChild(pPr, "sectPr")) reasons.push("Multiple page sections");
  }

  for (const tag of ["drawing", "pict"]) {
    if (p.getElementsByTagNameNS(W, tag).length)
      reasons.push("Embedded images or graphics");
  }
  if (p.getElementsByTagNameNS(W, "hyperlink").length)
    reasons.push("Hyperlinks");
  if (
    p.getElementsByTagNameNS(W, "footnoteReference").length ||
    p.getElementsByTagNameNS(W, "endnoteReference").length
  )
    reasons.push("Footnotes or endnotes");
  if (
    p.getElementsByTagNameNS(W, "smartTag").length ||
    p.getElementsByTagNameNS(W, "customXml").length
  )
    reasons.push("Custom XML or smart tags");
  for (const br of Array.from(p.getElementsByTagNameNS(W, "br"))) {
    const bt = (wAttr(br, "type") ?? "").toLowerCase();
    if (bt === "page" || bt === "column") reasons.push("Manual page breaks");
    else if (bt && bt !== "textwrapping")
      reasons.push(`Unsupported break type (${bt})`);
    if (wAttr(br, "clear")) reasons.push("Text-wrapping object breaks");
  }
  for (const el of Array.from(p.getElementsByTagName("*"))) {
    if (el.localName === "oMath" || el.localName === "oMathPara") {
      reasons.push("Equations");
      break;
    }
    if (el.localName === "AlternateContent") {
      reasons.push("Embedded shapes or graphics");
      break;
    }
  }
  const allowedPChildren = new Set([
    "pPr",
    "r",
    "proofErr",
    "bookmarkStart",
    "bookmarkEnd",
    "permStart",
    "permEnd",
  ]);
  const allowedRChildren = new Set([
    "rPr",
    "t",
    "tab",
    "br",
    "lastRenderedPageBreak",
  ]);
  for (const child of Array.from(p.children)) {
    if (child.namespaceURI !== W) {
      if (
        child.localName !== "oMath" &&
        child.localName !== "oMathPara" &&
        child.localName !== "AlternateContent"
      ) {
        reasons.push(`Unsupported Word layout element (${child.localName})`);
      }
      continue;
    }
    if (!allowedPChildren.has(child.localName)) {
      if (
        child.localName !== "hyperlink" &&
        child.localName !== "smartTag" &&
        child.localName !== "customXml"
      ) {
        reasons.push(`Unsupported paragraph element (${child.localName})`);
      }
      continue;
    }
    if (child.localName === "r") {
      for (const rc of Array.from(child.children)) {
        if (rc.namespaceURI !== W) {
          if (
            rc.localName !== "oMath" &&
            rc.localName !== "oMathPara" &&
            rc.localName !== "AlternateContent"
          ) {
            reasons.push(`Unsupported Word layout element (${rc.localName})`);
          }
          continue;
        }
        if (
          !allowedRChildren.has(rc.localName) &&
          rc.localName !== "drawing" &&
          rc.localName !== "pict" &&
          rc.localName !== "footnoteReference" &&
          rc.localName !== "endnoteReference"
        ) {
          reasons.push(`Unsupported run element (${rc.localName})`);
        }
      }
    }
  }

  // Extract character-level styled segments so split placeholders across runs merge cleanly.
  const segments: { text: string; marks?: WordMarks }[] = [];
  for (const child of Array.from(p.children)) {
    if (child.namespaceURI !== W || child.localName !== "r") continue;
    const rPr = directChild(child, "rPr");
    const rFonts = rPr ? directChild(rPr, "rFonts") : undefined;
    const fontName =
      wAttr(rFonts, "ascii") ?? wAttr(rFonts, "hAnsi") ?? undefined;
    const szVal = rPr ? Number(wAttr(directChild(rPr, "sz"), "val") ?? "") : NaN;
    const sizePt =
      Number.isFinite(szVal) && szVal >= 16 && szVal <= 96
        ? Math.round(szVal / 2)
        : undefined;
    const marks = cleanMarks({
      bold: boolProp(rPr, "b"),
      italic: boolProp(rPr, "i"),
      underline: boolProp(rPr, "u"),
      font: fontName,
      size: sizePt,
    });
    let text = "";
    for (const node of Array.from(child.children)) {
      if (node.namespaceURI !== W) continue;
      if (node.localName === "t") {
        text += node.textContent ?? "";
      } else if (node.localName === "tab") {
        text += "\t";
      } else if (node.localName === "br") {
        const bt = (wAttr(node, "type") ?? "").toLowerCase();
        if ((!bt || bt === "textwrapping") && !wAttr(node, "clear")) {
          text += "\n";
        }
      }
    }
    if (text) segments.push({ text, marks });
  }

  const fullText = segments.map((s) => s.text).join("");
  if (BAD_MARKUP_RE.test(fullText.replace(PLACEHOLDER_MARKER_RE, ""))) {
    throw Error(
      "Use simple fields such as {{ first_name }}. Expressions and loops are unsupported.",
    );
  }

  // Map each character index in fullText to its segment's marks.
  const segBounds: { start: number; end: number; marks?: WordMarks }[] = [];
  let offset = 0;
  for (const seg of segments) {
    segBounds.push({ start: offset, end: offset + seg.text.length, marks: seg.marks });
    offset += seg.text.length;
  }
  const marksAt = (pos: number): WordMarks | undefined => {
    for (const b of segBounds) {
      if (pos >= b.start && pos < b.end) return b.marks;
    }
    return undefined;
  };

  const inlines: WordInline[] = [];
  const pushText = (text: string, marks?: WordMarks) => {
    if (!text) return;
    const prev = inlines[inlines.length - 1];
    if (prev && prev.type === "text" && marksEqual(prev.marks, marks)) {
      prev.text += text;
    } else {
      inlines.push({ type: "text", text, ...(marks ? { marks } : {}) });
    }
  };

  let cursor = 0;
  for (const match of fullText.matchAll(PLACEHOLDER_MARKER_RE)) {
    const start = match.index ?? 0;
    const stop = start + match[0].length;
    if (start > cursor) {
      for (const b of segBounds) {
        const s = Math.max(cursor, b.start);
        const e = Math.min(start, b.end);
        if (e > s) pushText(fullText.slice(s, e), b.marks);
      }
    }
    const fm = marksAt(start);
    inlines.push({ type: "field", name: match[1], ...(fm ? { marks: fm } : {}) });
    cursor = stop;
  }
  if (cursor < fullText.length) {
    for (const b of segBounds) {
      const s = Math.max(cursor, b.start);
      const e = Math.min(fullText.length, b.end);
      if (e > s) pushText(fullText.slice(s, e), b.marks);
    }
  }

  const block: WordParagraphBlock = {
    type: "paragraph",
    kind,
    align,
    list,
    ...(listNumId ? { listNumId } : {}),
    ...(indentLeft ? { indentLeft } : {}),
    ...(indentRight ? { indentRight } : {}),
    ...(firstLineIndent ? { firstLineIndent } : {}),
    inlines,
  };
  block.origXml = new XMLSerializer().serializeToString(p);
  block.origFingerprint = fingerprintBlock(block);
  return block;
}

export function parseWordForEditing(bytes: Uint8Array): ParsedWordResult {
  const files = unpackWord(bytes, true);
  const parts = Object.keys(files)
    .filter((n) => /^word\/(document|header\d*|footer\d*)\.xml$/.test(n))
    .sort();

  // First validate every part with the exact same limits & disallowed tag rules as studio/word.py
  const allFields = new Set<string>();
  let totalOccurrences = 0;
  let totalChars = 0;
  const preservedPartFields: { part: string; fields: string[] }[] = [];

  for (const part of parts) {
    const doc = parseXml(files[part]);
    if (
      DISALLOWED_W_TAGS.some(
        (name) => doc.getElementsByTagNameNS(W, name).length > 0,
      )
    )
      throw Error(
        "Remove tracked changes, hidden text, text boxes, content controls and Word field codes.",
      );
    const partFields: string[] = [];
    for (const p of Array.from(doc.getElementsByTagNameNS(W, "p"))) {
      const text = Array.from(p.getElementsByTagNameNS(W, "t"))
        .map((t) => t.textContent ?? "")
        .join("");
      totalChars += text.length + 1;
      if (BAD_MARKUP_RE.test(text.replace(PLACEHOLDER_MARKER_RE, "")))
        throw Error(
          "Use simple placeholders like {{ full_name }}. Expressions and loops are unsupported.",
        );
      for (const m of text.matchAll(PLACEHOLDER_MARKER_RE)) {
        totalOccurrences++;
        allFields.add(m[1]);
        partFields.push(m[1]);
      }
    }
    if (part !== "word/document.xml" && partFields.length) {
      preservedPartFields.push({ part, fields: partFields });
    }
  }
  if (allFields.size > 200 || totalOccurrences > 2000 || totalChars > 300000) {
    throw Error(
      "Use at most 200 names, 2,000 placeholders and 300,000 characters.",
    );
  }

  const mainDoc = parseXml(files["word/document.xml"]);
  const body = mainDoc.getElementsByTagNameNS(W, "body")[0];
  if (!body) throw Error(invalid);

  const numbering = readNumberingMap(files);
  const reasons: string[] = [];
  const lowerFiles = new Set(Object.keys(files).map((k) => k.toLowerCase()));
  if (
    lowerFiles.has("word/footnotes.xml") ||
    lowerFiles.has("word/endnotes.xml")
  ) {
    reasons.push("Footnotes or endnotes");
  }
  if (lowerFiles.has("word/comments.xml")) {
    reasons.push("Comments");
  }
  const warnings: string[] = [];
  const blocks: WordDocBlock[] = [];
  const simplifiedBlocks: WordParagraphBlock[] = [];
  let sectPrXml: string | undefined;
  let seenSectPr = false;
  let margins: WordPageMargins | undefined;
  let defaultFont: string | undefined;

  if (files["word/styles.xml"]) {
    const stylesDoc = parseXml(files["word/styles.xml"]);
    const docDefaults = stylesDoc.getElementsByTagNameNS(W, "docDefaults")[0];
    const rPrDefault = docDefaults
      ? directChild(docDefaults, "rPrDefault")
      : undefined;
    const defRPr = rPrDefault ? directChild(rPrDefault, "rPr") : undefined;
    const defFonts = defRPr ? directChild(defRPr, "rFonts") : undefined;
    const df = wAttr(defFonts, "ascii") ?? wAttr(defFonts, "hAnsi");
    if (df) defaultFont = df;
  }

  const serializer = new XMLSerializer();
  const rootEl = mainDoc.documentElement;
  const docAttrs = Array.from(rootEl.attributes)
    .map((a) => `${a.name}="${a.value.replaceAll('"', "&quot;")}"`)
    .join(" ");

  for (const child of Array.from(body.children)) {
    if (child.namespaceURI !== W) {
      reasons.push(`Unsupported Word layout element (${child.localName})`);
      continue;
    }
    if (child.localName === "sectPr") {
      if (seenSectPr) reasons.push("Multiple page sections");
      seenSectPr = true;
      sectPrXml = serializer.serializeToString(child);
      const cols = directChild(child, "cols");
      const rawCols = wAttr(cols, "num");
      const colChildren = cols
        ? Array.from(cols.children).filter(
            (c) => c.namespaceURI === W && c.localName === "col",
          )
        : [];
      if (
        (rawCols !== null &&
          (!/^\d+$/.test(rawCols) || Number(rawCols) > 1)) ||
        colChildren.length > 1
      ) {
        reasons.push("Multi-column page layout");
      }
      const pgMar = directChild(child, "pgMar");
      if (pgMar) {
        const lTw = Number(wAttr(pgMar, "left") ?? "1440");
        const rTw = Number(wAttr(pgMar, "right") ?? "1440");
        margins = {
          left: Math.max(0.5, Math.min(2.5, roundIn(lTw / 1440) || 1)),
          right: Math.max(0.5, Math.min(2.5, roundIn(rTw / 1440) || 1)),
        };
      }
      continue;
    }
    if (
      child.localName === "bookmarkStart" ||
      child.localName === "bookmarkEnd"
    ) {
      continue;
    }
    if (child.localName === "p") {
      const parsed = parseParagraphElement(child, numbering, reasons);
      blocks.push(parsed);
      simplifiedBlocks.push({
        type: "paragraph",
        kind: parsed.kind,
        align: parsed.align,
        list: parsed.list,
        inlines: parsed.inlines,
      });
      continue;
    }
    if (child.localName === "tbl") {
      const nestedTables = child.getElementsByTagNameNS(W, "tbl").length > 0;
      const merged =
        child.getElementsByTagNameNS(W, "gridSpan").length > 0 ||
        child.getElementsByTagNameNS(W, "vMerge").length > 0 ||
        child.getElementsByTagNameNS(W, "hMerge").length > 0;
      const tblPr = directChild(child, "tblPr");
      const floating = Boolean(tblPr && directChild(tblPr, "tblpPr"));
      const graphics =
        child.getElementsByTagNameNS(W, "drawing").length > 0 ||
        child.getElementsByTagNameNS(W, "pict").length > 0 ||
        child.getElementsByTagNameNS(W, "hyperlink").length > 0 ||
        child.getElementsByTagNameNS(W, "footnoteReference").length > 0 ||
        child.getElementsByTagNameNS(W, "endnoteReference").length > 0 ||
        child.getElementsByTagNameNS(W, "smartTag").length > 0 ||
        child.getElementsByTagNameNS(W, "customXml").length > 0 ||
        Array.from(child.getElementsByTagName("*")).some(
          (el) =>
            el.localName === "oMath" ||
            el.localName === "oMathPara" ||
            el.localName === "AlternateContent",
        );
      const unknownTblChild = Array.from(child.children).some(
        (c) =>
          c.namespaceURI !== W ||
          ![
            "tblPr",
            "tblGrid",
            "tr",
            "bookmarkStart",
            "bookmarkEnd",
          ].includes(c.localName),
      );
      const tblParagraphs = Array.from(child.getElementsByTagNameNS(W, "p"));
      const tblTexts: string[] = [];
      const tblFields: string[] = [];
      for (const tp of tblParagraphs) {
        const t = Array.from(tp.getElementsByTagNameNS(W, "t"))
          .map((n) => n.textContent ?? "")
          .join("");
        tblTexts.push(t);
        for (const m of t.matchAll(PLACEHOLDER_MARKER_RE)) tblFields.push(m[1]);
        simplifiedBlocks.push({
          type: "paragraph",
          kind: "paragraph",
          align: "left",
          list: null,
          inlines: splitTextToInlines(t),
        });
      }
      if (nestedTables || merged || floating || graphics || unknownTblChild) {
        reasons.push(
          "Complex tables (merged cells, nested tables, or embedded graphics)",
        );
      } else {
        const rows = Array.from(child.children).filter(
          (c) => c.namespaceURI === W && c.localName === "tr",
        ).length;
        blocks.push({
          type: "preserved",
          label: `Preserved table (${rows} ${rows === 1 ? "row" : "rows"})`,
          previewText: tblTexts.filter(Boolean).join(" · "),
          xml: serializer.serializeToString(child),
          fields: tblFields,
        });
        warnings.push(
          "Tables in this document stay untouched when you save.",
        );
      }
      continue;
    }
    reasons.push(`Unsupported Word layout element (${child.localName})`);
  }

  const hasHeaderFooter = parts.some((p) => p !== "word/document.xml");
  if (hasHeaderFooter) {
    warnings.push(
      "Headers or footers in this document stay untouched when you save.",
    );
  }

  if (!blocks.length) {
    blocks.push({
      type: "paragraph",
      kind: "paragraph",
      align: "left",
      list: null,
      inlines: [],
    });
  }
  if (!simplifiedBlocks.length) {
    simplifiedBlocks.push({
      type: "paragraph",
      kind: "paragraph",
      align: "left",
      list: null,
      inlines: [],
    });
  }

  if (reasons.length > 0) {
    return {
      editable: false,
      reasons: [...new Set(reasons)],
      simplified: { blocks: simplifiedBlocks },
      fields: [...allFields],
    };
  }

  return {
    editable: true,
    doc: {
      blocks,
      margins,
      defaultFont,
      preservedPartFields: preservedPartFields.length
        ? preservedPartFields
        : undefined,
      baseFiles: files,
      sectPrXml,
      docAttrs,
    },
    warnings: [...new Set(warnings)],
  };
}

function defaultStylesXml(fontName = "Source Serif 4") {
  const safeFont = asXml(fontName).replaceAll('"', "&quot;");
  return (
    xmlHeader +
    `<w:styles xmlns:w="${W}">` +
    `<w:docDefaults><w:rPrDefault><w:rPr>` +
    `<w:rFonts w:ascii="${safeFont}" w:hAnsi="${safeFont}" w:cs="${safeFont}"/>` +
    `<w:sz w:val="24"/><w:szCs w:val="24"/>` +
    `</w:rPr></w:rPrDefault>` +
    `<w:pPrDefault><w:pPr><w:spacing w:after="140" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault>` +
    `</w:docDefaults>` +
    `<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>` +
    `<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>` +
    `<w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="0"/></w:pPr>` +
    `<w:rPr><w:b/><w:sz w:val="36"/><w:szCs w:val="36"/></w:rPr></w:style>` +
    `<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>` +
    `<w:pPr><w:keepNext/><w:spacing w:before="200" w:after="80"/><w:outlineLvl w:val="1"/></w:pPr>` +
    `<w:rPr><w:b/><w:sz w:val="28"/><w:szCs w:val="28"/></w:rPr></w:style>` +
    `<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/>` +
    `<w:pPr><w:spacing w:after="80"/></w:pPr></w:style>` +
    `</w:styles>`
  );
}

function buildSectPr(
  existingXml: string | undefined,
  margins?: WordPageMargins,
  docAttrs?: string,
): string {
  const leftTw = Math.round((margins?.left ?? 1) * 1440);
  const rightTw = Math.round((margins?.right ?? 1) * 1440);
  if (!existingXml) {
    return (
      `<w:sectPr>` +
      `<w:pgSz w:w="12240" w:h="15840"/>` +
      `<w:pgMar w:top="1440" w:right="${rightTw}" w:bottom="1440" w:left="${leftTw}" w:header="720" w:footer="720" w:gutter="0"/>` +
      `</w:sectPr>`
    );
  }
  if (!margins) return existingXml;
  const attrs = docAttrs || `xmlns:w="${W}"`;
  const wrapped = parseXml(
    strToU8(xmlHeader + `<w:document ${attrs}>${existingXml}</w:document>`),
  );
  const sectPr = wrapped.getElementsByTagNameNS(W, "sectPr")[0];
  if (!sectPr) return existingXml;
  let pgMar = directChild(sectPr, "pgMar");
  if (!pgMar) {
    pgMar = wrapped.createElementNS(W, "w:pgMar");
    pgMar.setAttributeNS(W, "w:top", "1440");
    pgMar.setAttributeNS(W, "w:bottom", "1440");
    pgMar.setAttributeNS(W, "w:header", "720");
    pgMar.setAttributeNS(W, "w:footer", "720");
    pgMar.setAttributeNS(W, "w:gutter", "0");
    sectPr.appendChild(pgMar);
  }
  pgMar.setAttributeNS(W, "w:left", String(leftTw));
  pgMar.setAttributeNS(W, "w:right", String(rightTw));
  return new XMLSerializer().serializeToString(sectPr);
}

function ensureContentTypes(
  existing: Uint8Array | undefined,
  needStyles: boolean,
  needNumbering: boolean,
) {
  if (!existing) {
    return strToU8(
      xmlHeader +
        `<Types xmlns="${PKG_CT}">` +
        `<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>` +
        `<Default Extension="xml" ContentType="application/xml"/>` +
        `<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>` +
        (needStyles
          ? `<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>`
          : "") +
        (needNumbering
          ? `<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>`
          : "") +
        `</Types>`,
    );
  }
  const doc = parseXml(existing);
  const root = doc.documentElement;
  const overrides = new Set(
    Array.from(root.children)
      .filter((c) => c.localName === "Override")
      .map((c) => c.getAttribute("PartName")?.toLowerCase()),
  );
  const addOverride = (partName: string, contentType: string) => {
    if (overrides.has(partName.toLowerCase())) return;
    const el = doc.createElementNS(root.namespaceURI || PKG_CT, "Override");
    el.setAttribute("PartName", partName);
    el.setAttribute("ContentType", contentType);
    root.appendChild(el);
  };
  if (needStyles) {
    addOverride(
      "/word/styles.xml",
      "application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml",
    );
  }
  if (needNumbering) {
    addOverride(
      "/word/numbering.xml",
      "application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml",
    );
  }
  return strToU8(new XMLSerializer().serializeToString(doc));
}

function ensureDocumentRels(
  existing: Uint8Array | undefined,
  needStyles: boolean,
  needNumbering: boolean,
) {
  if (!existing) {
    let id = 1;
    let body = "";
    if (needStyles) {
      body += `<Relationship Id="rId${id++}" Type="${STYLES_REL}" Target="styles.xml"/>`;
    }
    if (needNumbering) {
      body += `<Relationship Id="rId${id++}" Type="${NUMBERING_REL}" Target="numbering.xml"/>`;
    }
    return strToU8(
      xmlHeader + `<Relationships xmlns="${PKG_RELS}">${body}</Relationships>`,
    );
  }
  const doc = parseXml(existing);
  const root = doc.documentElement;
  const rels = Array.from(root.children);
  const usedIds = new Set(rels.map((r) => r.getAttribute("Id") ?? ""));
  const hasType = (type: string) =>
    rels.some((r) => r.getAttribute("Type") === type);
  const nextId = () => {
    let i = 1;
    while (usedIds.has("rId" + i)) i++;
    usedIds.add("rId" + i);
    return "rId" + i;
  };
  const addRel = (type: string, target: string) => {
    if (hasType(type)) return;
    const el = doc.createElementNS(root.namespaceURI || PKG_RELS, "Relationship");
    el.setAttribute("Id", nextId());
    el.setAttribute("Type", type);
    el.setAttribute("Target", target);
    root.appendChild(el);
  };
  if (needStyles) addRel(STYLES_REL, "styles.xml");
  if (needNumbering) addRel(NUMBERING_REL, "numbering.xml");
  return strToU8(new XMLSerializer().serializeToString(doc));
}

function buildNumberingXml(
  existing: Uint8Array | undefined,
  bulletNumId: number | null,
  numberNumIds: number[],
) {
  let maxAbs = 0;
  let maxNum = 0;
  let baseDoc: Document | null = null;
  if (existing) {
    baseDoc = parseXml(existing);
    for (const el of Array.from(baseDoc.getElementsByTagNameNS(W, "abstractNum"))) {
      maxAbs = Math.max(maxAbs, Number(wAttr(el, "abstractNumId") ?? "0") + 1);
    }
    for (const el of Array.from(baseDoc.getElementsByTagNameNS(W, "num"))) {
      maxNum = Math.max(maxNum, Number(wAttr(el, "numId") ?? "0") + 1);
    }
  }
  const absBullet = maxAbs;
  const absDecimal = maxAbs + 1;
  const bulletId = bulletNumId !== null ? Math.max(1, maxNum + 1) : 0;
  let nextNum = bulletId ? bulletId + 1 : Math.max(1, maxNum + 1);
  const numberIds = numberNumIds.map(() => nextNum++);

  const absBulletXml =
    `<w:abstractNum w:abstractNumId="${absBullet}">` +
    `<w:multiLevelType w:val="singleLevel"/>` +
    `<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/><w:lvlJc w:val="left"/>` +
    `<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>`;
  const absDecimalXml =
    `<w:abstractNum w:abstractNumId="${absDecimal}">` +
    `<w:multiLevelType w:val="singleLevel"/>` +
    `<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/><w:lvlJc w:val="left"/>` +
    `<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>`;

  const numsXml =
    (bulletId
      ? `<w:num w:numId="${bulletId}"><w:abstractNumId w:val="${absBullet}"/></w:num>`
      : "") +
    numberIds
      .map(
        (nid) =>
          `<w:num w:numId="${nid}"><w:abstractNumId w:val="${absDecimal}"/>` +
          `<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>`,
      )
      .join("");

  if (!baseDoc) {
    const out =
      xmlHeader +
      `<w:numbering xmlns:w="${W}">` +
      (bulletId ? absBulletXml : "") +
      (numberIds.length ? absDecimalXml : "") +
      numsXml +
      `</w:numbering>`;
    return { xmlBytes: strToU8(out), bulletId, numberIds };
  }

  // Merge new definitions cleanly into existing numbering.xml
  const fragment = parseXml(
    strToU8(
      xmlHeader +
        `<w:numbering xmlns:w="${W}">` +
        (bulletId ? absBulletXml : "") +
        (numberIds.length ? absDecimalXml : "") +
        numsXml +
        `</w:numbering>`,
    ),
  );
  const root = baseDoc.documentElement;
  const firstNum = root.getElementsByTagNameNS(W, "num")[0] ?? null;
  for (const abs of Array.from(
    fragment.documentElement.getElementsByTagNameNS(W, "abstractNum"),
  )) {
    root.insertBefore(baseDoc.importNode(abs, true), firstNum);
  }
  for (const num of Array.from(
    fragment.documentElement.getElementsByTagNameNS(W, "num"),
  )) {
    root.appendChild(baseDoc.importNode(num, true));
  }
  return {
    xmlBytes: strToU8(new XMLSerializer().serializeToString(baseDoc)),
    bulletId,
    numberIds,
  };
}

function serializeRuns(inlines: WordInline[]): string {
  if (!inlines.length) return "";
  return inlines
    .map((item) => {
      const m = item.marks;
      const rPrParts: string[] = [];
      if (m?.font) {
        const f = asXml(m.font).replaceAll('"', "&quot;");
        rPrParts.push(`<w:rFonts w:ascii="${f}" w:hAnsi="${f}" w:cs="${f}"/>`);
      }
      if (m?.bold) rPrParts.push("<w:b/>");
      if (m?.italic) rPrParts.push("<w:i/>");
      if (m?.underline) rPrParts.push('<w:u w:val="single"/>');
      if (m?.size) {
        const halfPts = Math.round(m.size * 2);
        rPrParts.push(`<w:sz w:val="${halfPts}"/><w:szCs w:val="${halfPts}"/>`);
      }
      const rPr = rPrParts.length ? `<w:rPr>${rPrParts.join("")}</w:rPr>` : "";
      const raw = item.type === "field" ? `{{ ${item.name} }}` : item.text;
      if (item.type === "text" && (raw.includes("\t") || raw.includes("\n"))) {
        const inner = raw
          .split(/(\t|\n)/)
          .map((part) => {
            if (part === "\t") return "<w:tab/>";
            if (part === "\n") return "<w:br/>";
            return part ? `<w:t xml:space="preserve">${asXml(part)}</w:t>` : "";
          })
          .join("");
        return `<w:r>${rPr}${inner}</w:r>`;
      }
      return `<w:r>${rPr}<w:t xml:space="preserve">${asXml(raw)}</w:t></w:r>`;
    })
    .join("");
}

export function collectDocFields(doc: WordDocModel): {
  unique: string[];
  occurrences: number;
  chars: number;
  badMarkup: boolean;
} {
  const unique = new Set<string>();
  let occurrences = 0;
  let chars = 0;
  let badMarkup = false;

  for (const block of doc.blocks) {
    if (block.type === "preserved") {
      chars += block.previewText.length + 1;
      for (const name of block.fields) {
        unique.add(name);
        occurrences++;
      }
      continue;
    }
    let lineText = "";
    for (const inline of block.inlines) {
      if (inline.type === "field") {
        if (!validPlaceholderName(inline.name)) badMarkup = true;
        unique.add(inline.name);
        occurrences++;
        lineText += `{{ ${inline.name} }}`;
      } else {
        if (BAD_MARKUP_RE.test(inline.text)) badMarkup = true;
        lineText += inline.text;
      }
    }
    chars += lineText.length + 1;
  }
  for (const part of doc.preservedPartFields ?? []) {
    for (const name of part.fields) {
      unique.add(name);
      occurrences++;
    }
  }
  return { unique: [...unique], occurrences, chars, badMarkup };
}

export function serializeWordDoc(
  doc: WordDocModel,
  options: { requireFields?: boolean } = {},
): { bytes: Uint8Array; blob: Blob; fields: string[]; occurrences: number } {
  const { requireFields = true } = options;
  const stats = collectDocFields(doc);
  if (stats.badMarkup) {
    throw Error(
      "Use simple fields such as {{ first_name }}. Expressions and loops are unsupported.",
    );
  }
  if (requireFields && stats.unique.length === 0) {
    throw Error("Add at least one field such as {{ first_name }}.");
  }
  if (
    stats.unique.length > 200 ||
    stats.occurrences > 2000 ||
    stats.chars > 300000
  ) {
    throw Error(
      "Use at most 200 names, 2,000 placeholders and 300,000 characters.",
    );
  }

  // Identify which paragraphs need fresh bullet/number numbering definitions vs
  // reusing their existing numId from baseFiles["word/numbering.xml"].
  const existingNumbering = doc.baseFiles
    ? readNumberingMap(doc.baseFiles)
    : new Map<string, "bullet" | "number">();
  const canReuseNumId = (block: WordParagraphBlock) =>
    Boolean(
      block.list &&
        block.listNumId &&
        /^\d+$/.test(block.listNumId) &&
        existingNumbering.get(block.listNumId) === block.list,
    );

  let needsBullet = false;
  const numberGroups: number[] = [];
  const blockNumberGroup = new Map<number, number>();
  let inNumberRun = false;

  doc.blocks.forEach((block, idx) => {
    if (block.type !== "paragraph") {
      inNumberRun = false;
      return;
    }
    const unchanged =
      !!block.origXml && block.origFingerprint === fingerprintBlock(block);
    if (block.list === "bullet") {
      inNumberRun = false;
      if (!unchanged && !canReuseNumId(block)) needsBullet = true;
    } else if (block.list === "number") {
      if (!unchanged && !canReuseNumId(block)) {
        if (!inNumberRun) {
          numberGroups.push(numberGroups.length);
          inNumberRun = true;
        }
        blockNumberGroup.set(idx, numberGroups.length - 1);
      } else {
        inNumberRun = false;
      }
    } else {
      inNumberRun = false;
    }
  });

  const files: Unzipped = doc.baseFiles ? { ...doc.baseFiles } : {};
  const needNewNumbering = needsBullet || numberGroups.length > 0;
  let bulletId = 0;
  let numberIds: number[] = [];

  if (needNewNumbering) {
    const built = buildNumberingXml(
      files["word/numbering.xml"],
      needsBullet ? 1 : null,
      numberGroups,
    );
    files["word/numbering.xml"] = built.xmlBytes;
    bulletId = built.bulletId;
    numberIds = built.numberIds;
  }

  if (!files["word/styles.xml"]) {
    files["word/styles.xml"] = strToU8(defaultStylesXml(doc.defaultFont));
  }

  const needStylesRel = true;
  const needNumberingRel = Boolean(files["word/numbering.xml"]);

  files["[Content_Types].xml"] = ensureContentTypes(
    files["[Content_Types].xml"],
    needStylesRel,
    needNumberingRel,
  );
  if (!files["_rels/.rels"]) {
    files["_rels/.rels"] = strToU8(
      xmlHeader +
        `<Relationships xmlns="${PKG_RELS}">` +
        `<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>` +
        `</Relationships>`,
    );
  }
  files["word/_rels/document.xml.rels"] = ensureDocumentRels(
    files["word/_rels/document.xml.rels"],
    needStylesRel,
    needNumberingRel,
  );

  const bodyXml = doc.blocks
    .map((block, idx) => {
      if (block.type === "preserved") return block.xml;
      if (block.origXml && block.origFingerprint === fingerprintBlock(block)) {
        return block.origXml;
      }
      const pPrParts: string[] = [];
      if (block.kind === "heading1") {
        pPrParts.push('<w:pStyle w:val="Heading1"/>');
      } else if (block.kind === "heading2") {
        pPrParts.push('<w:pStyle w:val="Heading2"/>');
      } else if (block.list) {
        pPrParts.push('<w:pStyle w:val="ListParagraph"/>');
      }
      if (block.list === "bullet") {
        const bid = canReuseNumId(block)
          ? block.listNumId
          : bulletId
            ? String(bulletId)
            : "";
        if (bid) {
          pPrParts.push(
            `<w:numPr><w:ilvl w:val="0"/><w:numId w:val="${bid}"/></w:numPr>`,
          );
        }
      } else if (block.list === "number") {
        const gid = blockNumberGroup.get(idx);
        const nid = canReuseNumId(block)
          ? block.listNumId
          : gid !== undefined && numberIds[gid]
            ? String(numberIds[gid])
            : "";
        if (nid) {
          pPrParts.push(
            `<w:numPr><w:ilvl w:val="0"/><w:numId w:val="${nid}"/></w:numPr>`,
          );
        }
      }
      if (block.align && block.align !== "left") {
        pPrParts.push(`<w:jc w:val="${block.align}"/>`);
      }
      if (!block.list) {
        const indAttrs: string[] = [];
        if (block.indentLeft && block.indentLeft > 0) {
          indAttrs.push(`w:left="${Math.round(block.indentLeft * 1440)}"`);
        }
        if (block.indentRight && block.indentRight > 0) {
          indAttrs.push(`w:right="${Math.round(block.indentRight * 1440)}"`);
        }
        if (block.firstLineIndent && block.firstLineIndent > 0) {
          indAttrs.push(`w:firstLine="${Math.round(block.firstLineIndent * 1440)}"`);
        } else if (block.firstLineIndent && block.firstLineIndent < 0) {
          indAttrs.push(`w:hanging="${Math.round(-block.firstLineIndent * 1440)}"`);
        }
        if (indAttrs.length) pPrParts.push(`<w:ind ${indAttrs.join(" ")}/>`);
      }
      const pPr = pPrParts.length ? `<w:pPr>${pPrParts.join("")}</w:pPr>` : "";
      const runs = serializeRuns(block.inlines);
      return `<w:p>${pPr}${runs}</w:p>`;
    })
    .join("");

  const attrs = doc.docAttrs || `xmlns:w="${W}"`;
  const sectPr = buildSectPr(doc.sectPrXml, doc.margins, attrs);
  files["word/document.xml"] = strToU8(
    xmlHeader +
      `<w:document ${attrs}><w:body>${bodyXml}${sectPr}</w:body></w:document>`,
  );

  // Use deterministic entry ordering and a fixed DOS timestamp so unchanged
  // authored drafts serialize to identical bytes regardless of elapsed time.
  const orderedFiles: Unzipped = {};
  for (const key of Object.keys(files).sort()) {
    orderedFiles[key] = files[key];
  }
  const fixedMtime = new Date(2000, 0, 1, 0, 0, 0);
  const bytes = new Uint8Array(zipSync(orderedFiles, { mtime: fixedMtime }));
  return {
    bytes,
    blob: new Blob([bytes], { type: wordMime }),
    fields: stats.unique,
    occurrences: stats.occurrences,
  };
}
