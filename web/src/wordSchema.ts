import {
  Fragment,
  Node as PMNode,
  Schema,
  Slice,
  type Mark,
  type MarkType,
} from "prosemirror-model";
import {
  type Command,
  type EditorState,
  TextSelection,
  type Transaction,
} from "prosemirror-state";
import { setBlockType, toggleMark } from "prosemirror-commands";
import {
  liftListItem,
  splitListItem,
  wrapInList,
} from "prosemirror-schema-list";
import {
  PLACEHOLDER_MARKER_RE,
  splitTextToInlines,
  type WordDocBlock,
  type WordDocModel,
  type WordInline,
  type WordMarks,
  type WordParagraphBlock,
} from "./word";
import {
  clampFontSize,
  cssFontFamily,
  DEFAULT_WORD_FONT,
  DEFAULT_WORD_FONT_SIZE,
  resolveWordFont,
} from "./wordFonts";

function blockStyleString(attrs: Record<string, unknown>): string | undefined {
  const parts: string[] = [];
  const align = attrs.align as string;
  if (align && align !== "left") parts.push(`text-align: ${align}`);
  const il = Number(attrs.indentLeft || 0);
  const ir = Number(attrs.indentRight || 0);
  const fl = Number(attrs.firstLineIndent || 0);
  if (il > 0) parts.push(`padding-left: calc(${il} / var(--page-printable, 6.5) * 100%)`);
  if (ir > 0) parts.push(`padding-right: calc(${ir} / var(--page-printable, 6.5) * 100%)`);
  if (fl !== 0) parts.push(`text-indent: calc(${fl} / var(--page-printable, 6.5) * 100%)`);
  return parts.length ? parts.join("; ") : undefined;
}

export const wordSchema = new Schema({
  nodes: {
    doc: {
      content: "(paragraph | heading | bullet_list | ordered_list | preserved_block)+",
    },
    paragraph: {
      content: "inline*",
      group: "block",
      attrs: {
        align: { default: "left" },
        indentLeft: { default: 0 },
        indentRight: { default: 0 },
        firstLineIndent: { default: 0 },
        origXml: { default: null },
        origFingerprint: { default: null },
      },
      parseDOM: [
        {
          tag: "p",
          getAttrs(dom) {
            const el = dom as HTMLElement;
            const align = el.style.textAlign;
            return {
              align:
                align === "center" || align === "right" ? align : "left",
            };
          },
        },
      ],
      toDOM(node) {
        const style = blockStyleString(node.attrs);
        return ["p", style ? { style } : {}, 0];
      },
    },
    heading: {
      content: "inline*",
      group: "block",
      defining: true,
      attrs: {
        level: { default: 1 },
        align: { default: "left" },
        indentLeft: { default: 0 },
        indentRight: { default: 0 },
        firstLineIndent: { default: 0 },
        origXml: { default: null },
        origFingerprint: { default: null },
      },
      parseDOM: [
        { tag: "h1", attrs: { level: 1 } },
        { tag: "h2", attrs: { level: 2 } },
      ],
      toDOM(node) {
        const tag = node.attrs.level === 2 ? "h2" : "h1";
        const style = blockStyleString(node.attrs);
        return [tag, style ? { style } : {}, 0];
      },
    },
    bullet_list: {
      content: "list_item+",
      group: "block",
      attrs: { listNumId: { default: null } },
      parseDOM: [{ tag: "ul" }],
      toDOM() {
        return ["ul", 0];
      },
    },
    ordered_list: {
      content: "list_item+",
      group: "block",
      attrs: { listNumId: { default: null } },
      parseDOM: [{ tag: "ol" }],
      toDOM() {
        return ["ol", 0];
      },
    },
    list_item: {
      content: "paragraph",
      defining: true,
      parseDOM: [{ tag: "li" }],
      toDOM() {
        return ["li", 0];
      },
    },
    preserved_block: {
      group: "block",
      atom: true,
      selectable: true,
      attrs: {
        label: { default: "Preserved table" },
        previewText: { default: "" },
        xml: { default: "" },
        fields: { default: [] as string[] },
      },
      toDOM(node) {
        return [
          "div",
          {
            class: "word-preserved-block",
            contenteditable: "false",
          },
          ["strong", node.attrs.label as string],
          ...(node.attrs.previewText
            ? [["span", node.attrs.previewText as string]]
            : []),
        ];
      },
    },
    text: {
      group: "inline",
    },
    hard_break: {
      inline: true,
      group: "inline",
      selectable: false,
      parseDOM: [{ tag: "br" }],
      toDOM() {
        return ["br"];
      },
    },
    field: {
      group: "inline",
      inline: true,
      atom: true,
      selectable: true,
      draggable: true,
      attrs: {
        name: { default: "" },
        fieldKey: { default: "" },
      },
      parseDOM: [
        {
          tag: "span[data-field]",
          getAttrs(dom) {
            const el = dom as HTMLElement;
            const name = el.getAttribute("data-field") || "";
            if (!name) return false;
            return {
              name,
              fieldKey: el.getAttribute("data-key") || "",
            };
          },
        },
      ],
      toDOM(node) {
        return [
          "span",
          {
            class: "word-token",
            "data-field": node.attrs.name as string,
            "data-key": node.attrs.fieldKey as string,
            contenteditable: "false",
            draggable: "true",
          },
          node.attrs.name as string,
        ];
      },
    },
  },
  marks: {
    strong: {
      parseDOM: [{ tag: "strong" }, { tag: "b" }],
      toDOM() {
        return ["strong", 0];
      },
    },
    em: {
      parseDOM: [{ tag: "em" }, { tag: "i" }],
      toDOM() {
        return ["em", 0];
      },
    },
    underline: {
      parseDOM: [{ tag: "u" }],
      toDOM() {
        return ["u", 0];
      },
    },
    fontFamily: {
      attrs: { font: {} },
      toDOM(mark) {
        const font = String(mark.attrs.font || "");
        const family = cssFontFamily(font) ?? font;
        return [
          "span",
          {
            style: `font-family: ${family}`,
            "data-font": font,
          },
          0,
        ];
      },
    },
    fontSize: {
      attrs: { size: {} },
      toDOM(mark) {
        const size = clampFontSize(Number(mark.attrs.size)) ?? DEFAULT_WORD_FONT_SIZE;
        return [
          "span",
          {
            style: `font-size: ${(size / DEFAULT_WORD_FONT_SIZE).toFixed(4)}em`,
            "data-size": String(size),
          },
          0,
        ];
      },
    },
  },
});

function marksToPM(marks?: WordMarks): Mark[] {
  if (!marks) return [];
  const out: Mark[] = [];
  if (marks.bold) out.push(wordSchema.marks.strong.create());
  if (marks.italic) out.push(wordSchema.marks.em.create());
  if (marks.underline) out.push(wordSchema.marks.underline.create());
  if (marks.font) {
    const resolved = resolveWordFont(marks.font);
    out.push(
      wordSchema.marks.fontFamily.create({
        font: resolved?.name ?? marks.font,
      }),
    );
  }
  const sz = clampFontSize(marks.size);
  if (sz) out.push(wordSchema.marks.fontSize.create({ size: sz }));
  return out;
}

function pmMarksToWord(marks: readonly Mark[]): WordMarks | undefined {
  const out: WordMarks = {};
  for (const m of marks) {
    if (m.type === wordSchema.marks.strong) out.bold = true;
    if (m.type === wordSchema.marks.em) out.italic = true;
    if (m.type === wordSchema.marks.underline) out.underline = true;
    if (m.type === wordSchema.marks.fontFamily && m.attrs.font) {
      out.font = String(m.attrs.font);
    }
    if (m.type === wordSchema.marks.fontSize && m.attrs.size) {
      out.size = Number(m.attrs.size);
    }
  }
  return Object.keys(out).length ? out : undefined;
}

function inlinesToPM(
  inlines: WordInline[],
  keyForName: (name: string) => string,
): PMNode[] {
  const nodes: PMNode[] = [];
  for (const item of inlines) {
    const marks = marksToPM(item.marks);
    if (item.type === "field") {
      nodes.push(
        wordSchema.nodes.field.create(
          { name: item.name, fieldKey: keyForName(item.name) },
          undefined,
          marks,
        ),
      );
    } else if (item.text) {
      if (item.text.includes("\n")) {
        const parts = item.text.split("\n");
        parts.forEach((part, idx) => {
          if (part) nodes.push(wordSchema.text(part, marks));
          if (idx < parts.length - 1) {
            nodes.push(wordSchema.nodes.hard_break.create(null, undefined, marks));
          }
        });
      } else {
        nodes.push(wordSchema.text(item.text, marks));
      }
    }
  }
  return nodes;
}

export function wordDocToPM(
  doc: WordDocModel,
  keyForName: (name: string) => string,
): PMNode {
  const children: PMNode[] = [];
  let pendingList: {
    kind: "bullet" | "number";
    listNumId: string | null;
    items: PMNode[];
  } | null = null;

  const flushList = () => {
    if (!pendingList) return;
    const listType =
      pendingList.kind === "bullet"
        ? wordSchema.nodes.bullet_list
        : wordSchema.nodes.ordered_list;
    children.push(
      listType.create({ listNumId: pendingList.listNumId }, pendingList.items),
    );
    pendingList = null;
  };

  for (const block of doc.blocks) {
    if (block.type === "preserved") {
      flushList();
      children.push(
        wordSchema.nodes.preserved_block.create({
          label: block.label,
          previewText: block.previewText,
          xml: block.xml,
          fields: block.fields,
        }),
      );
      continue;
    }
    const content = inlinesToPM(block.inlines, keyForName);
    if (block.list) {
      const blockNumId = block.listNumId ?? null;
      if (
        pendingList &&
        (pendingList.kind !== block.list ||
          pendingList.listNumId !== blockNumId)
      ) {
        flushList();
      }
      if (!pendingList) {
        pendingList = {
          kind: block.list,
          listNumId: blockNumId,
          items: [],
        };
      }
      const para = wordSchema.nodes.paragraph.create(
        {
          align: block.align ?? "left",
          origXml: block.origXml ?? null,
          origFingerprint: block.origFingerprint ?? null,
        },
        content,
      );
      pendingList.items.push(wordSchema.nodes.list_item.create(null, para));
      continue;
    }
    flushList();
    if (block.kind === "heading1" || block.kind === "heading2") {
      children.push(
        wordSchema.nodes.heading.create(
          {
            level: block.kind === "heading2" ? 2 : 1,
            align: block.align ?? "left",
            indentLeft: block.indentLeft ?? 0,
            indentRight: block.indentRight ?? 0,
            firstLineIndent: block.firstLineIndent ?? 0,
            origXml: block.origXml ?? null,
            origFingerprint: block.origFingerprint ?? null,
          },
          content,
        ),
      );
    } else {
      children.push(
        wordSchema.nodes.paragraph.create(
          {
            align: block.align ?? "left",
            indentLeft: block.indentLeft ?? 0,
            indentRight: block.indentRight ?? 0,
            firstLineIndent: block.firstLineIndent ?? 0,
            origXml: block.origXml ?? null,
            origFingerprint: block.origFingerprint ?? null,
          },
          content,
        ),
      );
    }
  }
  flushList();
  if (!children.length) {
    children.push(wordSchema.nodes.paragraph.create());
  }
  return wordSchema.nodes.doc.create(null, children);
}

function pmTextblockToInlines(block: PMNode): WordInline[] {
  const inlines: WordInline[] = [];
  const pushText = (text: string, marks?: WordMarks) => {
    const prev = inlines[inlines.length - 1];
    if (
      prev &&
      prev.type === "text" &&
      JSON.stringify(prev.marks ?? null) === JSON.stringify(marks ?? null)
    ) {
      prev.text += text;
    } else {
      inlines.push({
        type: "text",
        text,
        ...(marks ? { marks } : {}),
      });
    }
  };
  block.forEach((child) => {
    const marks = pmMarksToWord(child.marks);
    if (child.type === wordSchema.nodes.field) {
      inlines.push({
        type: "field",
        name: String(child.attrs.name || ""),
        ...(marks ? { marks } : {}),
      });
    } else if (child.type === wordSchema.nodes.hard_break) {
      pushText("\n", marks);
    } else if (child.isText && child.text) {
      pushText(child.text, marks);
    }
  });
  return inlines;
}

export function pmToWordDoc(
  pmDoc: PMNode,
  template?: Pick<
    WordDocModel,
    "baseFiles" | "sectPrXml" | "docAttrs" | "preservedPartFields" | "margins" | "defaultFont"
  >,
): WordDocModel {
  const blocks: WordDocBlock[] = [];
  pmDoc.forEach((node) => {
    if (node.type === wordSchema.nodes.preserved_block) {
      blocks.push({
        type: "preserved",
        label: String(node.attrs.label || "Preserved table"),
        previewText: String(node.attrs.previewText || ""),
        xml: String(node.attrs.xml || ""),
        fields: Array.isArray(node.attrs.fields)
          ? (node.attrs.fields as string[])
          : [],
      });
      return;
    }
    if (
      node.type === wordSchema.nodes.bullet_list ||
      node.type === wordSchema.nodes.ordered_list
    ) {
      const listKind =
        node.type === wordSchema.nodes.bullet_list ? "bullet" : "number";
      const listNumId =
        typeof node.attrs.listNumId === "string" && node.attrs.listNumId
          ? node.attrs.listNumId
          : undefined;
      node.forEach((li) => {
        const p = li.firstChild;
        if (!p) return;
        const block: WordParagraphBlock = {
          type: "paragraph",
          kind: "paragraph",
          align: (p.attrs.align as "left" | "center" | "right") || "left",
          list: listKind,
          ...(listNumId ? { listNumId } : {}),
          inlines: pmTextblockToInlines(p),
          origXml: (p.attrs.origXml as string | null) ?? undefined,
          origFingerprint:
            (p.attrs.origFingerprint as string | null) ?? undefined,
        };
        blocks.push(block);
      });
      return;
    }
    const kind =
      node.type === wordSchema.nodes.heading
        ? node.attrs.level === 2
          ? "heading2"
          : "heading1"
        : "paragraph";
    blocks.push({
      type: "paragraph",
      kind,
      align: (node.attrs.align as "left" | "center" | "right") || "left",
      list: null,
      ...(Number(node.attrs.indentLeft) ? { indentLeft: Number(node.attrs.indentLeft) } : {}),
      ...(Number(node.attrs.indentRight) ? { indentRight: Number(node.attrs.indentRight) } : {}),
      ...(Number(node.attrs.firstLineIndent)
        ? { firstLineIndent: Number(node.attrs.firstLineIndent) }
        : {}),
      inlines: pmTextblockToInlines(node),
      origXml: (node.attrs.origXml as string | null) ?? undefined,
      origFingerprint:
        (node.attrs.origFingerprint as string | null) ?? undefined,
    });
  });
  return {
    blocks,
    margins: template?.margins,
    defaultFont: template?.defaultFont,
    baseFiles: template?.baseFiles,
    sectPrXml: template?.sectPrXml,
    docAttrs: template?.docAttrs,
    preservedPartFields: template?.preservedPartFields,
  };
}

export type FieldOccurrence = {
  name: string;
  fieldKey: string;
  pos: number;
  index: number;
  domId: string;
};

export function scanOccurrences(pmDoc: PMNode): FieldOccurrence[] {
  const counts = new Map<string, number>();
  const list: FieldOccurrence[] = [];
  pmDoc.descendants((node, pos) => {
    if (node.type === wordSchema.nodes.field) {
      const name = String(node.attrs.name || "");
      const fieldKey = String(node.attrs.fieldKey || name);
      const index = counts.get(name) ?? 0;
      counts.set(name, index + 1);
      list.push({
        name,
        fieldKey,
        pos,
        index,
        domId: "we-" + name + "-" + index,
      });
    }
  });
  return list;
}

export function isMarkActive(state: EditorState, markType: MarkType): boolean {
  const { from, $from, to, empty } = state.selection;
  if (empty) {
    return Boolean(
      markType.isInSet(state.storedMarks || $from.marks()),
    );
  }
  return state.doc.rangeHasMark(from, to, markType);
}

export function activeBlockInfo(state: EditorState): {
  style: "paragraph" | "heading1" | "heading2";
  align: "left" | "center" | "right";
  list: "bullet" | "number" | null;
  indentLeft: number;
  indentRight: number;
  firstLineIndent: number;
} {
  const { $from } = state.selection;
  let list: "bullet" | "number" | null = null;
  for (let d = $from.depth; d > 0; d--) {
    const n = $from.node(d);
    if (n.type === wordSchema.nodes.bullet_list) {
      list = "bullet";
      break;
    }
    if (n.type === wordSchema.nodes.ordered_list) {
      list = "number";
      break;
    }
  }
  const parent = $from.parent;
  const style =
    parent.type === wordSchema.nodes.heading
      ? parent.attrs.level === 2
        ? "heading2"
        : "heading1"
      : "paragraph";
  const align =
    parent.attrs?.align === "center" || parent.attrs?.align === "right"
      ? (parent.attrs.align as "center" | "right")
      : "left";
  return {
    style,
    align,
    list,
    indentLeft: Number(parent.attrs?.indentLeft || 0),
    indentRight: Number(parent.attrs?.indentRight || 0),
    firstLineIndent: Number(parent.attrs?.firstLineIndent || 0),
  };
}

export function activeFontInfo(
  state: EditorState,
  defaultFont = DEFAULT_WORD_FONT.name,
): { font: string; size: number } {
  const { from, $from, to, empty } = state.selection;
  const marks = empty
    ? state.storedMarks || $from.marks()
    : state.doc.resolve(Math.min(from + 1, to)).marks();
  const fm = wordSchema.marks.fontFamily.isInSet(marks);
  const sm = wordSchema.marks.fontSize.isInSet(marks);
  const resolved = resolveWordFont(fm ? String(fm.attrs.font) : defaultFont);
  return {
    font: resolved?.name ?? defaultFont,
    size: clampFontSize(sm ? Number(sm.attrs.size) : undefined) ?? DEFAULT_WORD_FONT_SIZE,
  };
}

export function setFontFamily(font: string): Command {
  return (state, dispatch) => {
    const mark = wordSchema.marks.fontFamily.create({ font });
    const { from, to, empty } = state.selection;
    if (!dispatch) return true;
    const tr = state.tr;
    if (empty) {
      tr.removeStoredMark(wordSchema.marks.fontFamily);
      tr.addStoredMark(mark);
    } else {
      tr.removeMark(from, to, wordSchema.marks.fontFamily);
      tr.addMark(from, to, mark);
    }
    dispatch(tr.scrollIntoView());
    return true;
  };
}

export function setFontSize(size: number): Command {
  return (state, dispatch) => {
    const clean = clampFontSize(size) ?? DEFAULT_WORD_FONT_SIZE;
    const mark = wordSchema.marks.fontSize.create({ size: clean });
    const { from, to, empty } = state.selection;
    if (!dispatch) return true;
    const tr = state.tr;
    if (empty) {
      tr.removeStoredMark(wordSchema.marks.fontSize);
      tr.addStoredMark(mark);
    } else {
      tr.removeMark(from, to, wordSchema.marks.fontSize);
      tr.addMark(from, to, mark);
    }
    dispatch(tr.scrollIntoView());
    return true;
  };
}

export function setParagraphIndents(patch: {
  indentLeft?: number;
  indentRight?: number;
  firstLineIndent?: number;
}): Command {
  return (state, dispatch) => {
    const { from, to } = state.selection;
    const tr = state.tr;
    let changed = false;
    state.doc.nodesBetween(from, to, (node, pos) => {
      if (
        node.type === wordSchema.nodes.paragraph ||
        node.type === wordSchema.nodes.heading
      ) {
        const nextAttrs = {
          ...node.attrs,
          ...(patch.indentLeft !== undefined ? { indentLeft: patch.indentLeft } : {}),
          ...(patch.indentRight !== undefined ? { indentRight: patch.indentRight } : {}),
          ...(patch.firstLineIndent !== undefined
            ? { firstLineIndent: patch.firstLineIndent }
            : {}),
        };
        if (
          nextAttrs.indentLeft !== node.attrs.indentLeft ||
          nextAttrs.indentRight !== node.attrs.indentRight ||
          nextAttrs.firstLineIndent !== node.attrs.firstLineIndent
        ) {
          tr.setNodeMarkup(pos, undefined, nextAttrs);
          changed = true;
        }
      }
    });
    if (!changed) return false;
    dispatch?.(tr.scrollIntoView());
    return true;
  };
}

export function setBlockStyle(
  style: "paragraph" | "heading1" | "heading2",
): Command {
  return (state, dispatch) => {
    const info = activeBlockInfo(state);
    if (info.list && style !== "paragraph") {
      // Lift out of list first, then convert to heading
      const lifted = liftListItem(wordSchema.nodes.list_item);
      if (lifted(state, (tr) => {
        const nextState = state.apply(tr);
        const level = style === "heading2" ? 2 : 1;
        setBlockType(wordSchema.nodes.heading, {
          level,
          align: info.align,
        })(nextState, (tr2) => {
          if (dispatch) {
            // Replay cleanly on original transaction
            tr2.steps.forEach((step) => tr.step(step));
            dispatch(tr.scrollIntoView());
          }
        });
      })) {
        return true;
      }
    }
    if (style === "paragraph") {
      return setBlockType(wordSchema.nodes.paragraph, {
        align: info.align,
      })(state, dispatch);
    }
    return setBlockType(wordSchema.nodes.heading, {
      level: style === "heading2" ? 2 : 1,
      align: info.align,
    })(state, dispatch);
  };
}

export function setAlignment(align: "left" | "center" | "right"): Command {
  return (state, dispatch) => {
    const { from, to } = state.selection;
    const tr = state.tr;
    let changed = false;
    state.doc.nodesBetween(from, to, (node, pos) => {
      if (
        node.type === wordSchema.nodes.paragraph ||
        node.type === wordSchema.nodes.heading
      ) {
        if (node.attrs.align !== align) {
          tr.setNodeMarkup(pos, undefined, { ...node.attrs, align });
          changed = true;
        }
      }
    });
    if (!changed) return false;
    dispatch?.(tr.scrollIntoView());
    return true;
  };
}

export function toggleList(kind: "bullet" | "number"): Command {
  return (state, dispatch) => {
    const info = activeBlockInfo(state);
    const targetList =
      kind === "bullet"
        ? wordSchema.nodes.bullet_list
        : wordSchema.nodes.ordered_list;
    if (info.list === kind) {
      return liftListItem(wordSchema.nodes.list_item)(state, dispatch);
    }
    if (info.list && info.list !== kind) {
      // Switch list wrapper type in place
      const { $from } = state.selection;
      for (let d = $from.depth; d > 0; d--) {
        const n = $from.node(d);
        if (
          n.type === wordSchema.nodes.bullet_list ||
          n.type === wordSchema.nodes.ordered_list
        ) {
          const pos = $from.before(d);
          if (dispatch) {
            dispatch(
              state.tr
                .setNodeMarkup(pos, targetList, { listNumId: null })
                .scrollIntoView(),
            );
          }
          return true;
        }
      }
    }
    // If currently a heading, convert to paragraph first before wrapping in list
    if (info.style !== "paragraph") {
      const tr = state.tr;
      const { from, to } = state.selection;
      state.doc.nodesBetween(from, to, (node, pos) => {
        if (node.type === wordSchema.nodes.heading) {
          tr.setNodeMarkup(pos, wordSchema.nodes.paragraph, {
            align: node.attrs.align,
            origXml: null,
            origFingerprint: null,
          });
        }
      });
      const intermediate = state.apply(tr);
      let applied = false;
      wrapInList(targetList)(intermediate, (tr2) => {
        applied = true;
        if (dispatch) {
          tr2.steps.forEach((step) => tr.step(step));
          dispatch(tr.scrollIntoView());
        }
      });
      return applied;
    }
    return wrapInList(targetList)(state, dispatch);
  };
}

export function enterInList(): Command {
  return (state, dispatch) => {
    const { $from, empty } = state.selection;
    if (
      empty &&
      $from.parent.content.size === 0 &&
      $from.depth >= 2 &&
      $from.node($from.depth - 1).type === wordSchema.nodes.list_item
    ) {
      return liftListItem(wordSchema.nodes.list_item)(state, dispatch);
    }
    return splitListItem(wordSchema.nodes.list_item)(state, dispatch);
  };
}

export function backspaceAtListStart(): Command {
  return (state, dispatch) => {
    const { $from, empty } = state.selection;
    if (!empty || $from.parentOffset !== 0) return false;
    if (
      $from.depth >= 2 &&
      $from.node($from.depth - 1).type === wordSchema.nodes.list_item
    ) {
      return liftListItem(wordSchema.nodes.list_item)(state, dispatch);
    }
    const info = activeBlockInfo(state);
    if (!info.list && (info.indentLeft > 0 || info.firstLineIndent > 0)) {
      if (info.indentLeft > 0) {
        const nextLeft = Math.max(0, Math.round((info.indentLeft - 0.5) * 8) / 8);
        return setParagraphIndents({ indentLeft: nextLeft })(state, dispatch);
      }
      const nextFirst = Math.max(
        0,
        Math.round((info.firstLineIndent - 0.5) * 8) / 8,
      );
      return setParagraphIndents({ firstLineIndent: nextFirst })(
        state,
        dispatch,
      );
    }
    return false;
  };
}

export function tabKeyCommand(getPrintableWidth: () => number): Command {
  return (state, dispatch) => {
    const { $from, $to, empty } = state.selection;
    const info = activeBlockInfo(state);
    const printable = Math.max(1.5, getPrintableWidth());

    // Multi-paragraph selection (outside lists): indent each selected block by +0.5"
    if (!empty && !$from.sameParent($to) && !info.list) {
      const tr = state.tr;
      let changed = false;
      state.doc.nodesBetween(state.selection.from, state.selection.to, (node, pos) => {
        if (
          node.type === wordSchema.nodes.paragraph ||
          node.type === wordSchema.nodes.heading
        ) {
          const cur = Number(node.attrs.indentLeft || 0);
          const right = Number(node.attrs.indentRight || 0);
          const maxLeft = Math.max(0, printable - right - 1.5);
          const next = Math.min(maxLeft, Math.round((cur + 0.5) * 8) / 8);
          if (next !== cur) {
            tr.setNodeMarkup(pos, undefined, { ...node.attrs, indentLeft: next });
            changed = true;
          }
        }
      });
      if (changed) dispatch?.(tr.scrollIntoView());
      return true;
    }

    // Start of a non-list paragraph: first-line indent +0.5", then left indent +0.5"
    if (empty && $from.parentOffset === 0 && !info.list) {
      const first = info.firstLineIndent;
      const left = info.indentLeft;
      const maxLeft = Math.max(0, printable - info.indentRight - 1.5);
      if (first < 0.5 && left === 0) {
        const nextFirst = Math.min(
          Math.max(0, printable - info.indentRight - 0.5),
          Math.round((first + 0.5) * 8) / 8,
        );
        setParagraphIndents({ firstLineIndent: nextFirst })(state, dispatch);
      } else {
        const nextLeft = Math.min(maxLeft, Math.round((left + 0.5) * 8) / 8);
        setParagraphIndents({ indentLeft: nextLeft })(state, dispatch);
      }
      return true;
    }

    // Mid-line or inside list: insert a literal tab stop character
    const marks = state.storedMarks || $from.marks();
    const tr = state.tr.replaceSelectionWith(wordSchema.text("\t", marks), false);
    dispatch?.(tr.scrollIntoView());
    return true;
  };
}

export function shiftTabKeyCommand(): Command {
  return (state, dispatch) => {
    const { $from, $to, empty } = state.selection;
    const info = activeBlockInfo(state);

    if (!empty && !$from.sameParent($to) && !info.list) {
      const tr = state.tr;
      let changed = false;
      state.doc.nodesBetween(state.selection.from, state.selection.to, (node, pos) => {
        if (
          node.type === wordSchema.nodes.paragraph ||
          node.type === wordSchema.nodes.heading
        ) {
          const cur = Number(node.attrs.indentLeft || 0);
          const next = Math.max(0, Math.round((cur - 0.5) * 8) / 8);
          if (next !== cur) {
            tr.setNodeMarkup(pos, undefined, { ...node.attrs, indentLeft: next });
            changed = true;
          }
        }
      });
      if (changed) {
        dispatch?.(tr.scrollIntoView());
        return true;
      }
    }

    if (!info.list && (info.indentLeft > 0 || info.firstLineIndent > 0)) {
      if (info.indentLeft > 0) {
        const nextLeft = Math.max(0, Math.round((info.indentLeft - 0.5) * 8) / 8);
        setParagraphIndents({ indentLeft: nextLeft })(state, dispatch);
      } else {
        const nextFirst = Math.max(
          0,
          Math.round((info.firstLineIndent - 0.5) * 8) / 8,
        );
        setParagraphIndents({ firstLineIndent: nextFirst })(state, dispatch);
      }
      return true;
    }

    // If immediately after a tab character, delete it
    if (empty && $from.parentOffset > 0) {
      const prevChar = state.doc.textBetween(
        state.selection.from - 1,
        state.selection.from,
      );
      if (prevChar === "\t") {
        dispatch?.(
          state.tr
            .delete(state.selection.from - 1, state.selection.from)
            .scrollIntoView(),
        );
        return true;
      }
    }

    return false;
  };
}

export function serializeSliceToPlainText(slice: Slice): string {
  const parts: string[] = [];
  const walk = (frag: Fragment, topLevel: boolean) => {
    frag.forEach((node) => {
      if (
        node.type === wordSchema.nodes.bullet_list ||
        node.type === wordSchema.nodes.ordered_list
      ) {
        walk(node.content, true);
        return;
      }
      if (node.type === wordSchema.nodes.list_item) {
        walk(node.content, true);
        return;
      }
      if (node.type === wordSchema.nodes.preserved_block) {
        parts.push(String(node.attrs.previewText || ""));
        return;
      }
      if (node.isTextblock) {
        let line = "";
        node.forEach((child) => {
          if (child.type === wordSchema.nodes.field) {
            line += `{{ ${child.attrs.name} }}`;
          } else if (child.type === wordSchema.nodes.hard_break) {
            line += "\n";
          } else if (child.isText) {
            line += child.text ?? "";
          }
        });
        parts.push(line);
        return;
      }
      if (topLevel && node.type === wordSchema.nodes.field) {
        parts.push(`{{ ${node.attrs.name} }}`);
      } else if (topLevel && node.isText) {
        parts.push(node.text ?? "");
      }
    });
  };
  walk(slice.content, true);
  return parts.join("\n");
}

export function buildPasteSlice(
  rawText: string,
  keyForName: (name: string) => string,
  activeMarks: readonly Mark[],
): Slice {
  const lines = rawText.split(/\r?\n/);
  const wordMarks = pmMarksToWord(activeMarks);
  if (lines.length === 1) {
    const nodes = inlinesToPM(splitTextToInlines(lines[0], wordMarks), keyForName);
    return new Slice(Fragment.from(nodes), 0, 0);
  }
  const paragraphs = lines.map((line) =>
    wordSchema.nodes.paragraph.create(
      null,
      inlinesToPM(splitTextToInlines(line, wordMarks), keyForName),
    ),
  );
  return new Slice(Fragment.from(paragraphs), 1, 1);
}

export function maybeConvertTypedPlaceholder(
  state: EditorState,
  from: number,
  to: number,
  inserted: string,
  keyForName: (name: string) => string,
): Transaction | null {
  if (!inserted.includes("}")) return null;
  const $from = state.doc.resolve(from);
  const blockStart = $from.start();
  const before = state.doc.textBetween(blockStart, from, "\0", "\0") + inserted;
  // Find a valid {{ name }} right at the end of `before`
  PLACEHOLDER_MARKER_RE.lastIndex = 0;
  let lastMatch: RegExpExecArray | null = null;
  let m: RegExpExecArray | null;
  while ((m = PLACEHOLDER_MARKER_RE.exec(before)) !== null) {
    if (m.index + m[0].length === before.length) {
      lastMatch = m;
    }
  }
  if (!lastMatch) return null;
  const name = lastMatch[1];
  const replaceFrom = blockStart + lastMatch.index;
  const marks = state.storedMarks || $from.marks();
  const node = wordSchema.nodes.field.create(
    { name, fieldKey: keyForName(name) },
    undefined,
    marks,
  );
  const tr = state.tr.replaceWith(replaceFrom, to, node);
  tr.setSelection(TextSelection.create(tr.doc, replaceFrom + node.nodeSize));
  return tr;
}

export function insertHardBreak(): Command {
  return (state, dispatch) => {
    const marks = state.storedMarks || state.selection.$from.marks();
    const br = wordSchema.nodes.hard_break.create(null, undefined, marks);
    dispatch?.(state.tr.replaceSelectionWith(br, false).scrollIntoView());
    return true;
  };
}

export { toggleMark };
