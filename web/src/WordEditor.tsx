import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlignCenter,
  AlignLeft,
  AlignRight,
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  Bold,
  ChevronRight,
  Italic,
  Link2,
  List,
  ListChecks,
  ListOrdered,
  Minus,
  Plus,
  Redo2,
  RotateCcw,
  Ruler,
  Scan,
  Search,
  SquareCheckBig,
  Trash2,
  Type,
  Underline,
  Undo2,
  X,
} from "lucide-react";
import { EditorState, Plugin, PluginKey, TextSelection } from "prosemirror-state";
import { Decoration, DecorationSet, EditorView } from "prosemirror-view";
import { closeHistory, history, redo, undo } from "prosemirror-history";
import { keymap } from "prosemirror-keymap";
import { baseKeymap } from "prosemirror-commands";
import "prosemirror-view/style/prosemirror.css";

import { Modal } from "./AISettings";
import {
  DefaultValueInput,
  TextTransformSelect,
  defaultBadge,
  describeDefaultRule,
} from "./DefaultValueInput";
import { PresetSelect } from "./Mapper";
import {
  parseCustomOptions,
  presetLabel,
  questionOptions,
  usePresets,
  validateCustomOptions,
} from "./presets";
import { types } from "./SmartMapping";
import type {
  Binding,
  Format,
  Project,
  Question,
  TextTransform,
  WordEditIntent,
} from "./types";
import {
  collectDocFields,
  labelFromPlaceholder,
  serializeWordDoc,
  suggestPlaceholderName,
  validPlaceholderName,
  type WordDocModel,
  type WordPageMargins,
} from "./word";
import {
  DEFAULT_WORD_FONT,
  DEFAULT_WORD_FONT_SIZE,
  WORD_FONTS,
  WORD_FONT_SIZES,
  cssFontFamily,
  resolveWordFont,
} from "./wordFonts";
import { PAGE_WIDTH_IN, WordRuler } from "./WordRuler";
import {
  activeBlockInfo,
  activeFontInfo,
  backspaceAtListStart,
  buildPasteSlice,
  enterInList,
  insertHardBreak,
  isMarkActive,
  maybeConvertTypedPlaceholder,
  pmToWordDoc,
  scanOccurrences,
  serializeSliceToPlainText,
  setAlignment,
  setBlockStyle,
  setFontFamily,
  setFontSize,
  setParagraphIndents,
  shiftTabKeyCommand,
  tabKeyCommand,
  toggleList,
  toggleMark,
  wordDocToPM,
  wordSchema,
  type FieldOccurrence,
} from "./wordSchema";

export type WordSaveReconciliation = {
  message: string;
  savedProjectId?: string;
  savedRevision?: number;
  savedName?: string;
  savedMode?: "replace" | "copy";
  pendingMode: "replace" | "copy";
  pendingCopyName?: string;
  checkLabel: string;
  saveLabel: string;
};

export type WordEditorSavePayload = {
  name: string;
  blob: Blob;
  bytes: Uint8Array;
  saveMode?: "replace" | "copy";
  copyName?: string;
  editIntent: WordEditIntent;
  sourceHash?: string;
  forceExplicitSave?: boolean;
  meta: {
    renames: Record<string, string>;
    questions: Question[];
    fieldMap: Record<string, Binding>;
  };
};

type FieldMeta = {
  key: string;
  name: string;
  originId?: string;
  originName?: string;
  questionId: string;
  reason?: string;
};

type HighlightState = {
  selectedQuestionId: string;
  fieldToQuestion: Map<string, string>;
  pulsedDomId: string;
};

const highlightPluginKey = new PluginKey<HighlightState>("wordFieldHighlight");

type FieldDragState = {
  fromPos: number | null;
  dropPos: number | null;
};

const fieldDragPluginKey = new PluginKey<FieldDragState>("wordFieldDrag");

function createFieldDragPlugin(onSelectField: (fieldName: string) => void) {
  function resolveDropPos(view: EditorView, clientX: number, clientY: number): number | null {
    const coords = view.posAtCoords({ left: clientX, top: clientY });
    if (!coords) return null;
    const pos = Math.max(0, Math.min(coords.pos, view.state.doc.content.size));
    const $pos = view.state.doc.resolve(pos);
    if ($pos.parent.inlineContent) return pos;
    if (coords.inside >= 0) {
      const inner = view.state.doc.nodeAt(coords.inside);
      if (inner && inner.inlineContent) {
        return Math.max(
          coords.inside + 1,
          Math.min(pos, coords.inside + 1 + inner.content.size),
        );
      }
    }
    return null;
  }

  function setDragState(view: EditorView, next: FieldDragState) {
    const prev = fieldDragPluginKey.getState(view.state);
    if (prev && prev.fromPos === next.fromPos && prev.dropPos === next.dropPos) {
      return;
    }
    view.dispatch(
      view.state.tr
        .setMeta("addToHistory", false)
        .setMeta(fieldDragPluginKey, next),
    );
  }

  return new Plugin<FieldDragState>({
    key: fieldDragPluginKey,
    state: {
      init: () => ({ fromPos: null, dropPos: null }),
      apply(tr, prev) {
        const meta = tr.getMeta(fieldDragPluginKey) as FieldDragState | undefined;
        if (meta) return meta;
        if (tr.docChanged && prev.fromPos !== null) {
          return { fromPos: null, dropPos: null };
        }
        return prev;
      },
    },
    props: {
      decorations(state) {
        const ds = fieldDragPluginKey.getState(state);
        if (!ds || ds.fromPos === null) return DecorationSet.empty;
        const decos: Decoration[] = [];
        const node = state.doc.nodeAt(ds.fromPos);
        if (node && node.type === wordSchema.nodes.field) {
          decos.push(
            Decoration.node(ds.fromPos, ds.fromPos + node.nodeSize, {
              class: "word-token-dragging",
            }),
          );
        }
        if (
          ds.dropPos !== null &&
          ds.dropPos !== ds.fromPos &&
          (!node || ds.dropPos !== ds.fromPos + node.nodeSize)
        ) {
          decos.push(
            Decoration.widget(
              ds.dropPos,
              () => {
                const caret = document.createElement("span");
                caret.className = "word-drop-caret";
                caret.setAttribute("aria-hidden", "true");
                return caret;
              },
              { side: -1 },
            ),
          );
        }
        return DecorationSet.create(state.doc, decos);
      },
      handleDOMEvents: {
        dragstart(view, event) {
          if (!view.editable) {
            event.preventDefault();
            return true;
          }
          const target = event.target as HTMLElement | null;
          const tokenEl = target?.closest?.(".word-token") as HTMLElement | null;
          if (!tokenEl) return false;
          const occs = scanOccurrences(view.state.doc);
          let match = tokenEl.id
            ? occs.find((o) => o.domId === tokenEl.id)
            : undefined;
          if (!match) {
            const rect = tokenEl.getBoundingClientRect();
            const coords = view.posAtCoords({
              left: rect.left + rect.width / 2,
              top: rect.top + rect.height / 2,
            });
            if (coords) {
              match = occs.find(
                (o) => o.pos === coords.pos || o.pos === coords.inside,
              );
            }
          }
          if (!match) return false;
          const node = view.state.doc.nodeAt(match.pos);
          if (!node || node.type !== wordSchema.nodes.field) return false;
          onSelectField(match.name);
          if (event.dataTransfer) {
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData(
              "application/x-docky-field",
              JSON.stringify({ pos: match.pos, name: match.name }),
            );
            event.dataTransfer.setData("text/plain", `{{ ${match.name} }}`);
          }
          setDragState(view, { fromPos: match.pos, dropPos: null });
          return true;
        },
        dragover(view, event) {
          if (!view.editable) {
            event.preventDefault();
            return true;
          }
          const ds = fieldDragPluginKey.getState(view.state);
          if (!ds || ds.fromPos === null) return false;
          event.preventDefault();
          if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
          const dropPos = resolveDropPos(view, event.clientX, event.clientY);
          setDragState(view, { fromPos: ds.fromPos, dropPos });
          return true;
        },
        drop(view, event) {
          if (!view.editable) {
            event.preventDefault();
            return true;
          }
          const ds = fieldDragPluginKey.getState(view.state);
          if (!ds || ds.fromPos === null) return false;
          event.preventDefault();
          const fromPos = ds.fromPos;
          const dropPos =
            resolveDropPos(view, event.clientX, event.clientY) ?? ds.dropPos;
          setDragState(view, { fromPos: null, dropPos: null });
          if (dropPos === null) return true;
          const node = view.state.doc.nodeAt(fromPos);
          if (!node || node.type !== wordSchema.nodes.field) return true;
          if (dropPos === fromPos || dropPos === fromPos + node.nodeSize) {
            return true;
          }
          const $target = view.state.doc.resolve(dropPos);
          if (!$target.parent.inlineContent) return true;
          const marks = node.marks.length ? node.marks : $target.marks();
          const moved = wordSchema.nodes.field.create(node.attrs, undefined, marks);
          const tr = closeHistory(view.state.tr);
          tr.delete(fromPos, fromPos + node.nodeSize);
          const mappedPos = tr.mapping.map(dropPos);
          tr.insert(mappedPos, moved);
          tr.setSelection(TextSelection.create(tr.doc, mappedPos + moved.nodeSize));
          view.dispatch(tr.scrollIntoView());
          view.dispatch(closeHistory(view.state.tr));
          view.focus();
          return true;
        },
        dragend(view) {
          const ds = fieldDragPluginKey.getState(view.state);
          if (ds && ds.fromPos !== null) {
            setDragState(view, { fromPos: null, dropPos: null });
          }
          return false;
        },
      },
    },
  });
}

function createHighlightPlugin(initial: HighlightState) {
  return new Plugin<HighlightState>({
    key: highlightPluginKey,
    state: {
      init: () => initial,
      apply(tr, prev) {
        const meta = tr.getMeta(highlightPluginKey) as HighlightState | undefined;
        return meta ?? prev;
      },
    },
    props: {
      decorations(state) {
        const hs = highlightPluginKey.getState(state);
        if (!hs) return DecorationSet.empty;
        const occs = scanOccurrences(state.doc);
        const decos: Decoration[] = occs.map((occ) => {
          const qId = hs.fieldToQuestion.get(occ.name) ?? "";
          const cls =
            "word-token" +
            (!qId ? " blank" : qId === hs.selectedQuestionId ? " chosen" : "") +
            (hs.pulsedDomId === occ.domId ? " pulse" : "");
          return Decoration.node(occ.pos, occ.pos + 1, {
            id: occ.domId,
            class: cls,
            role: "button",
            tabindex: "-1",
            "aria-label": `Field ${occ.name} · ${occ.index + 1}`,
          });
        });
        return DecorationSet.create(state.doc, decos);
      },
    },
  });
}

function initAuthoringState(initialDoc: WordDocModel, existing?: Project) {
  const metas = new Map<string, FieldMeta>();
  const questions: Question[] = existing
    ? structuredClone(existing.spec.questions)
    : [];

  if (existing) {
    for (const f of existing.fields) {
      const b = existing.spec.bindings[f.id] ?? { question: "" };
      metas.set(f.name, {
        key: f.id,
        name: f.name,
        originId: f.id,
        originName: f.name,
        questionId: b.question,
        reason: b.reason,
      });
    }
  }

  let nextQ = questions.length;
  let nextKey = metas.size;
  const usedQIds = new Set(questions.map((q) => q.id));

  const ensureField = (name: string): FieldMeta => {
    const found = metas.get(name);
    if (found) return found;
    let qid = "q" + nextQ++;
    while (usedQIds.has(qid)) qid = "q_" + crypto.randomUUID().replaceAll("-", "");
    usedQIds.add(qid);
    questions.push({
      id: qid,
      prompt: labelFromPlaceholder(name),
      group: "Document details",
      type: "text",
      format: "text",
      required: true,
      when: "",
      review: false,
    });
    const meta: FieldMeta = {
      key: "k" + nextKey++,
      name,
      questionId: qid,
    };
    metas.set(name, meta);
    return meta;
  };

  const stats = collectDocFields(initialDoc);
  for (const name of stats.unique) {
    ensureField(name);
  }

  return { questions, metas: [...metas.values()] };
}

type Props = {
  mode: "create" | "revise";
  editIntent?: WordEditIntent;
  initialName: string;
  initialDoc: WordDocModel;
  warnings?: string[];
  existing?: Project;
  zoom: number;
  setZoom: (z: number) => void;
  onSave: (payload: WordEditorSavePayload) => Promise<boolean | void>;
  onCancel: () => void;
  onDirtyChange?: (dirty: boolean) => void;
  onRevealDoc?: () => void;
  onNameChange?: (name: string) => void;
  saveReconciliation?: WordSaveReconciliation | null;
  onDismissReconciliation?: () => void;
};

export function WordEditor({
  mode,
  editIntent,
  initialName,
  initialDoc,
  warnings = [],
  existing,
  zoom,
  setZoom,
  onSave,
  onCancel,
  onDirtyChange,
  onRevealDoc,
  onNameChange,
  saveReconciliation,
  onDismissReconciliation,
}: Props) {
  const initialState = useMemo(
    () => initAuthoringState(initialDoc, existing),
    [initialDoc, existing],
  );
  const presets = usePresets();
  const [name, setName] = useState(initialName);
  const [questions, setQuestions] = useState<Question[]>(initialState.questions);
  const [fieldMetas, setFieldMetas] = useState<FieldMeta[]>(initialState.metas);
  const [selected, setSelected] = useState<string>(
    initialState.questions[0]?.id ?? "",
  );
  const [search, setSearch] = useState("");
  const [occurrences, setOccurrences] = useState<FieldOccurrence[]>([]);
  const [pulsedDomId, setPulsedDomId] = useState("");
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [copyDialog, setCopyDialog] = useState<{
    name: string;
    error: string;
  } | null>(null);
  const resolvedIntent: WordEditIntent =
    mode === "create"
      ? (editIntent ?? "original")
      : (editIntent ?? "simplified-copy");
  const isSimplifiedCopy = resolvedIntent === "simplified-copy";
  const canSaveInPlace =
    mode === "revise" &&
    resolvedIntent === "original" &&
    existing?.canSaveInPlace === true;
  const saveInPlaceReason = isSimplifiedCopy
    ? "This is a simplified editable copy. Saving creates a separate copy and leaves the original Word file untouched."
    : existing?.saveInPlaceReason ||
      "This Word document cannot be replaced in place.";
  const [showRuler, setShowRuler] = useState(true);
  const [margins, setMargins] = useState<WordPageMargins>(
    initialDoc.margins ?? { left: 1, right: 1 },
  );
  const [defaultFont, setDefaultFont] = useState<string>(
    resolveWordFont(initialDoc.defaultFont)?.name ?? DEFAULT_WORD_FONT.name,
  );
  const [guideInches, setGuideInches] = useState<number | null>(null);

  // Toolbar reactive state
  const [toolbarState, setToolbarState] = useState({
    style: "paragraph" as "paragraph" | "heading1" | "heading2",
    align: "left" as "left" | "center" | "right",
    list: null as "bullet" | "number" | null,
    indentLeft: 0,
    indentRight: 0,
    firstLineIndent: 0,
    font:
      resolveWordFont(initialDoc.defaultFont)?.name ?? DEFAULT_WORD_FONT.name,
    size: DEFAULT_WORD_FONT_SIZE,
    bold: false,
    italic: false,
    underline: false,
    canUndo: false,
    canRedo: false,
  });

  // Insert field picker state
  const [picker, setPicker] = useState<{
    tab: "new" | "reuse";
    from: number;
    to: number;
    selectedText: string;
    label: string;
    placeholder: string;
    placeholderEdited: boolean;
    answerType: Format | "choice";
    transform: TextTransform;
    choiceSource: string;
    rawOptions: string;
    defaultValue: string;
    defaultToday: boolean;
    reuseId: string;
    error: string;
  } | null>(null);

  // Raw multi-line option text for custom multiple-choice questions edited in the right panel
  const [choiceDrafts, setChoiceDrafts] = useState<Record<string, string>>({});

  // Inline placeholder rename inputs keyed by FieldMeta.key
  const [renameInputs, setRenameInputs] = useState<Record<string, string>>({});
  const [renameErrors, setRenameErrors] = useState<Record<string, string>>({});

  const editorHostRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);
  const savingRef = useRef(false);
  const fieldMetasRef = useRef<FieldMeta[]>(fieldMetas);
  const questionsRef = useRef<Question[]>(questions);
  const selectedRef = useRef<string>(selected);
  const defaultFontRef = useRef<string>(defaultFont);
  const marginsRef = useRef<WordPageMargins>(margins);
  const stashedQuestionsRef = useRef<Map<string, Question>>(new Map());
  const stashedMetasRef = useRef<Map<string, FieldMeta>>(new Map());
  const keyCounterRef = useRef<number>(initialState.metas.length + 10);

  fieldMetasRef.current = fieldMetas;
  questionsRef.current = questions;
  selectedRef.current = selected;
  defaultFontRef.current = defaultFont;
  marginsRef.current = margins;

  // Track read-only preserved occurrences (simple tables + headers/footers)
  const preservedCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const block of initialDoc.blocks) {
      if (block.type === "preserved") {
        for (const f of block.fields) counts.set(f, (counts.get(f) ?? 0) + 1);
      }
    }
    for (const part of initialDoc.preservedPartFields ?? []) {
      for (const f of part.fields) counts.set(f, (counts.get(f) ?? 0) + 1);
    }
    return counts;
  }, [initialDoc]);

  const markDirty = () => {
    setDirty(true);
    onDirtyChange?.(true);
  };

  const keyForName = (fieldName: string): string => {
    const existingMeta =
      fieldMetasRef.current.find((m) => m.name === fieldName) ??
      stashedMetasRef.current.get(fieldName);
    if (existingMeta) return existingMeta.key;
    return "k" + keyCounterRef.current++;
  };

  function syncToolbar(state: EditorState) {
    const block = activeBlockInfo(state);
    const fontInfo = activeFontInfo(state, defaultFontRef.current);
    setToolbarState({
      style: block.style,
      align: block.align,
      list: block.list,
      indentLeft: block.indentLeft,
      indentRight: block.indentRight,
      firstLineIndent: block.firstLineIndent,
      font: fontInfo.font,
      size: fontInfo.size,
      bold: isMarkActive(state, wordSchema.marks.strong),
      italic: isMarkActive(state, wordSchema.marks.em),
      underline: isMarkActive(state, wordSchema.marks.underline),
      canUndo: undo(state),
      canRedo: redo(state),
    });
  }

  function syncFieldsFromDoc(pmDoc: ReturnType<typeof wordDocToPM>) {
    const occs = scanOccurrences(pmDoc);
    setOccurrences(occs);

    const namesInDoc = new Set<string>();
    const keyToName = new Map<string, string>();
    for (const occ of occs) {
      namesInDoc.add(occ.name);
      keyToName.set(occ.fieldKey, occ.name);
    }
    for (const nameKey of preservedCounts.keys()) {
      namesInDoc.add(nameKey);
    }

    let nextMetas = fieldMetasRef.current;
    let nextQuestions = questionsRef.current;
    let metasChanged = false;
    let questionsChanged = false;

    // If an undo reverted a placeholder rename, sync FieldMeta.name back from its fieldKey
    nextMetas = nextMetas.map((m) => {
      const docName = keyToName.get(m.key);
      if (docName && docName !== m.name) {
        metasChanged = true;
        return { ...m, name: docName };
      }
      return m;
    });

    // If a newly typed/pasted/undone placeholder appeared, ensure its FieldMeta & Question exist
    for (const fieldName of namesInDoc) {
      let meta = nextMetas.find((m) => m.name === fieldName);
      if (!meta) {
        const stashed = stashedMetasRef.current.get(fieldName);
        if (stashed) {
          meta = stashed;
          nextMetas = [...nextMetas, meta];
          metasChanged = true;
          if (
            meta.questionId &&
            !nextQuestions.some((q) => q.id === meta!.questionId)
          ) {
            const sq = stashedQuestionsRef.current.get(meta.questionId);
            if (sq) {
              nextQuestions = [...nextQuestions, sq];
              questionsChanged = true;
            }
          }
        } else {
          const qid = "q_" + crypto.randomUUID().replaceAll("-", "");
          const newQ: Question = {
            id: qid,
            prompt: labelFromPlaceholder(fieldName),
            group: "Document details",
            type: "text",
            format: "text",
            required: true,
            when: "",
            review: false,
          };
          const occ = occs.find((o) => o.name === fieldName);
          meta = {
            key: occ?.fieldKey || "k" + keyCounterRef.current++,
            name: fieldName,
            questionId: qid,
          };
          nextQuestions = [...nextQuestions, newQ];
          nextMetas = [...nextMetas, meta];
          metasChanged = true;
          questionsChanged = true;
        }
      } else if (
        meta.questionId &&
        !nextQuestions.some((q) => q.id === meta!.questionId)
      ) {
        const sq = stashedQuestionsRef.current.get(meta.questionId);
        if (sq) {
          nextQuestions = [...nextQuestions, sq];
          questionsChanged = true;
        }
      }
    }

    if (metasChanged) {
      fieldMetasRef.current = nextMetas;
      setFieldMetas(nextMetas);
    }
    if (questionsChanged) {
      questionsRef.current = nextQuestions;
      setQuestions(nextQuestions);
      if (!selectedRef.current && nextQuestions.length) {
        setSelected(nextQuestions[0].id);
      }
    }
  }

  function openInsertPicker() {
    if (savingRef.current) return;
    const view = viewRef.current;
    if (!view) return;
    const { from, to } = view.state.selection;
    const selectedText = view.state.doc.textBetween(from, to, " ").trim();
    const existingNames = new Set(fieldMetasRef.current.map((m) => m.name));
    const suggestedPlaceholder = selectedText
      ? suggestPlaceholderName(selectedText, existingNames)
      : "";
    setPicker({
      tab: "new",
      from,
      to,
      selectedText,
      label: selectedText,
      placeholder: suggestedPlaceholder,
      placeholderEdited: false,
      answerType: "text",
      transform: "",
      choiceSource: "__custom__",
      rawOptions: "",
      defaultValue: "",
      defaultToday: false,
      reuseId: selectedRef.current || questionsRef.current[0]?.id || "",
      error: "",
    });
  }

  // Mount ProseMirror EditorView once for this initialDoc
  useEffect(() => {
    const host = editorHostRef.current;
    if (!host) return;

    const pmDoc = wordDocToPM(initialDoc, keyForName);
    const initialFieldMap = new Map(
      initialState.metas.map((m) => [m.name, m.questionId]),
    );

    const state = EditorState.create({
      doc: pmDoc,
      plugins: [
        history(),
        keymap({
          "Mod-z": undo,
          "Shift-Mod-z": redo,
          "Mod-y": redo,
          "Mod-b": toggleMark(wordSchema.marks.strong),
          "Mod-i": toggleMark(wordSchema.marks.em),
          "Mod-u": toggleMark(wordSchema.marks.underline),
          "Mod-Shift-f": () => {
            openInsertPicker();
            return true;
          },
          "Alt-Shift-f": () => {
            openInsertPicker();
            return true;
          },
          "Shift-Enter": insertHardBreak(),
          Enter: enterInList(),
          Backspace: backspaceAtListStart(),
          Tab: tabKeyCommand(
            () => PAGE_WIDTH_IN - marginsRef.current.left - marginsRef.current.right,
          ),
          "Shift-Tab": shiftTabKeyCommand(),
          Escape: () => {
            viewRef.current?.dom.blur();
            return true;
          },
        }),
        keymap(baseKeymap),
        createHighlightPlugin({
          selectedQuestionId: initialState.questions[0]?.id ?? "",
          fieldToQuestion: initialFieldMap,
          pulsedDomId: "",
        }),
        createFieldDragPlugin((fname) => {
          const meta = fieldMetasRef.current.find((m) => m.name === fname);
          if (meta) setSelected(meta.questionId);
        }),
      ],
    });

    const view = new EditorView(host, {
      state,
      editable: () => !savingRef.current,
      attributes: {
        role: "textbox",
        "aria-multiline": "true",
        "aria-label": "Word document editor",
        "aria-readonly": "false",
        "aria-disabled": "false",
        class: "word-editor-content",
      },
      clipboardTextSerializer: serializeSliceToPlainText,
      handleTextInput(v, from, to, text) {
        if (savingRef.current) return true;
        const tr = maybeConvertTypedPlaceholder(
          v.state,
          from,
          to,
          text,
          keyForName,
        );
        if (tr) {
          v.dispatch(closeHistory(tr.scrollIntoView()));
          v.dispatch(closeHistory(v.state.tr));
          return true;
        }
        return false;
      },
      handlePaste(v, event) {
        event.preventDefault();
        if (savingRef.current) return true;
        const raw = event.clipboardData?.getData("text/plain") ?? "";
        if (!raw) return true;
        const marks = v.state.storedMarks || v.state.selection.$from.marks();
        const slice = buildPasteSlice(raw, keyForName, marks);
        v.dispatch(closeHistory(v.state.tr.replaceSelection(slice).scrollIntoView()));
        v.dispatch(closeHistory(v.state.tr));
        return true;
      },
      handleDrop(_v, event) {
        if (savingRef.current) {
          event.preventDefault();
          return true;
        }
        return false;
      },
      handleClickOn(_v, _pos, node) {
        if (node.type === wordSchema.nodes.field) {
          const fname = String(node.attrs.name || "");
          const meta = fieldMetasRef.current.find((m) => m.name === fname);
          if (meta) setSelected(meta.questionId);
          return false;
        }
        return false;
      },
      dispatchTransaction(tr) {
        if (savingRef.current && tr.docChanged) {
          return;
        }
        const next = view.state.apply(tr);
        view.updateState(next);
        syncToolbar(next);
        if (tr.docChanged) {
          markDirty();
          setError("");
          syncFieldsFromDoc(next.doc);
        }
      },
    });

    viewRef.current = view;
    syncToolbar(view.state);
    setOccurrences(scanOccurrences(view.state.doc));

    return () => {
      view.destroy();
      viewRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialDoc]);

  // Keep highlight decorations synced whenever selected question, fieldMetas, or pulse changes
  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    const fieldToQuestion = new Map(
      fieldMetas.map((m) => [m.name, m.questionId]),
    );
    const tr = view.state.tr
      .setMeta("addToHistory", false)
      .setMeta(highlightPluginKey, {
        selectedQuestionId: selected,
        fieldToQuestion,
        pulsedDomId,
      } satisfies HighlightState);
    view.dispatch(tr);
  }, [selected, fieldMetas, pulsedDomId]);

  // Warn before browser unload when unsaved changes exist
  useEffect(() => {
    if (!dirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [dirty]);

  // Helper to run a ProseMirror command from a toolbar button
  function exec(cmd: (s: EditorState, d?: (tr: EditorState["tr"]) => void) => boolean) {
    if (savingRef.current) return;
    const view = viewRef.current;
    if (!view) return;
    cmd(view.state, view.dispatch);
    view.focus();
  }

  // Compute live occurrence counts per field name
  const occsByName = useMemo(() => {
    const map = new Map<string, FieldOccurrence[]>();
    for (const occ of occurrences) {
      const list = map.get(occ.name);
      if (list) list.push(occ);
      else map.set(occ.name, [occ]);
    }
    return map;
  }, [occurrences]);

  const countForName = (fieldName: string) =>
    (occsByName.get(fieldName)?.length ?? 0) +
    (preservedCounts.get(fieldName) ?? 0);

  const totalLocations = useMemo(() => {
    let sum = occurrences.length;
    for (const n of preservedCounts.values()) sum += n;
    return sum;
  }, [occurrences, preservedCounts]);

  const activeMetas = useMemo(
    () => fieldMetas.filter((m) => countForName(m.name) > 0),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [fieldMetas, occsByName, preservedCounts],
  );

  const detachedMetas = useMemo(
    () => fieldMetas.filter((m) => countForName(m.name) === 0),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [fieldMetas, occsByName, preservedCounts],
  );

  function insertFieldToken(
    fieldName: string,
    fieldKey: string,
    range?: { from: number; to: number },
  ) {
    if (savingRef.current) return;
    const view = viewRef.current;
    if (!view) return;
    const from = range ? Math.min(range.from, view.state.doc.content.size) : view.state.selection.from;
    const to = range ? Math.min(range.to, view.state.doc.content.size) : view.state.selection.to;
    const $from = view.state.doc.resolve(from);
    const marks = view.state.storedMarks || $from.marks();
    const node = wordSchema.nodes.field.create(
      { name: fieldName, fieldKey },
      undefined,
      marks,
    );
    const tr = closeHistory(view.state.tr.replaceWith(from, to, node));
    tr.setSelection(TextSelection.create(tr.doc, from + node.nodeSize));
    view.dispatch(tr.scrollIntoView());
    view.dispatch(closeHistory(view.state.tr));
    view.focus();
  }

  function submitInsertPicker() {
    if (savingRef.current) return;
    if (!picker) return;
    if (picker.tab === "new") {
      const label = picker.label.trim();
      const ph = picker.placeholder.trim();
      if (!label) {
        setPicker({ ...picker, error: "Enter a question label." });
        return;
      }
      if (!validPlaceholderName(ph)) {
        setPicker({
          ...picker,
          error:
            "Start with a letter and use only letters, digits or underscores (up to 80 characters).",
        });
        return;
      }
      if (fieldMetas.some((m) => m.name === ph)) {
        setPicker({
          ...picker,
          error: `A placeholder named "${ph}" already exists. Choose a different name or reuse that question.`,
        });
        return;
      }
      let preset = "";
      let options: string[] = [];
      let format: Format = "text";
      if (picker.answerType === "choice") {
        if (picker.choiceSource === "__custom__") {
          options = parseCustomOptions(picker.rawOptions);
          const optErr = validateCustomOptions(options);
          if (optErr) {
            setPicker({ ...picker, error: optErr });
            return;
          }
        } else {
          preset = picker.choiceSource;
          const presetItems = presets?.options[preset] ?? [];
          if (!preset || !presetItems.length) {
            setPicker({
              ...picker,
              error: "Choose a built-in option list or enter custom options.",
            });
            return;
          }
        }
      } else {
        format = picker.answerType;
      }
      const allowedOpts = preset ? (presets?.options[preset] ?? []) : options;
      const cleanDefault =
        picker.answerType === "choice"
          ? allowedOpts.includes(picker.defaultValue)
            ? picker.defaultValue
            : ""
          : picker.defaultToday
            ? ""
            : picker.defaultValue.trim();
      const qid = "q_" + crypto.randomUUID().replaceAll("-", "");
      const newQ: Question = {
        id: qid,
        prompt: label,
        group: "Document details",
        type: "text",
        format,
        transform:
          format === "text" || format === "email" ? picker.transform : "",
        preset,
        options,
        default: cleanDefault,
        default_today: format === "date" && picker.defaultToday,
        required: true,
        when: "",
        review: false,
      };
      const newMeta: FieldMeta = {
        key: "k" + keyCounterRef.current++,
        name: ph,
        questionId: qid,
      };
      const nextQ = [...questions, newQ];
      const nextM = [...fieldMetas, newMeta];
      questionsRef.current = nextQ;
      fieldMetasRef.current = nextM;
      setQuestions(nextQ);
      setFieldMetas(nextM);
      setSelected(qid);
      const range = { from: picker.from, to: picker.to };
      setPicker(null);
      markDirty();
      insertFieldToken(ph, newMeta.key, range);
      return;
    }

    // Reuse existing question
    const targetQ = questions.find((q) => q.id === picker.reuseId);
    if (!targetQ) {
      setPicker({ ...picker, error: "Select a question to reuse." });
      return;
    }
    let meta = fieldMetas.find((m) => m.questionId === targetQ.id);
    if (!meta) {
      // Interview-only choice question being placed into document for the first time
      const existingNames = new Set(fieldMetas.map((m) => m.name));
      const ph = suggestPlaceholderName(targetQ.prompt, existingNames);
      meta = {
        key: "k" + keyCounterRef.current++,
        name: ph,
        questionId: targetQ.id,
      };
      const nextM = [...fieldMetas, meta];
      fieldMetasRef.current = nextM;
      setFieldMetas(nextM);
    }
    setSelected(targetQ.id);
    const range = { from: picker.from, to: picker.to };
    setPicker(null);
    markDirty();
    insertFieldToken(meta.name, meta.key, range);
  }

  function renamePlaceholder(meta: FieldMeta, rawNext: string) {
    if (savingRef.current) return;
    const nextName = rawNext.trim();
    if (nextName === meta.name) {
      setRenameErrors((prev) => ({ ...prev, [meta.key]: "" }));
      return;
    }
    if (!validPlaceholderName(nextName)) {
      setRenameErrors((prev) => ({
        ...prev,
        [meta.key]:
          "Use letters, digits or underscores, starting with a letter (max 80 chars).",
      }));
      return;
    }
    if (preservedCounts.has(meta.name)) {
      setRenameErrors((prev) => ({
        ...prev,
        [meta.key]:
          "This placeholder also appears in a preserved table, header or footer and cannot be renamed here.",
      }));
      return;
    }
    if (
      fieldMetas.some((m) => m.key !== meta.key && m.name === nextName) ||
      preservedCounts.has(nextName)
    ) {
      setRenameErrors((prev) => ({
        ...prev,
        [meta.key]: `“${nextName}” is already used by another field. Choose a unique name so answers stay separate.`,
      }));
      return;
    }
    const view = viewRef.current;
    if (!view) return;
    const nextMetas = fieldMetas.map((m) =>
      m.key === meta.key ? { ...m, name: nextName } : m,
    );
    fieldMetasRef.current = nextMetas;
    setFieldMetas(nextMetas);
    setRenameErrors((prev) => ({ ...prev, [meta.key]: "" }));
    setRenameInputs((prev) => {
      const copy = { ...prev };
      delete copy[meta.key];
      return copy;
    });

    const tr = view.state.tr;
    view.state.doc.descendants((node, pos) => {
      if (
        node.type === wordSchema.nodes.field &&
        (node.attrs.fieldKey === meta.key || node.attrs.name === meta.name)
      ) {
        tr.setNodeMarkup(pos, undefined, {
          ...node.attrs,
          name: nextName,
          fieldKey: meta.key,
        });
      }
    });
    if (tr.docChanged) {
      view.dispatch(closeHistory(tr));
      view.dispatch(closeHistory(view.state.tr));
    }
    markDirty();
  }

  function updateQuestion(qId: string, patch: Partial<Question>) {
    if (savingRef.current) return;
    const next = questions.map((q) => (q.id === qId ? { ...q, ...patch } : q));
    questionsRef.current = next;
    setQuestions(next);
    markDirty();
  }

  function dismissDetachedMeta(meta: FieldMeta, removeQuestion: boolean) {
    if (savingRef.current) return;
    stashedMetasRef.current.set(meta.name, meta);
    const nextMetas = fieldMetas.filter((m) => m.key !== meta.key);
    fieldMetasRef.current = nextMetas;
    setFieldMetas(nextMetas);
    if (removeQuestion && meta.questionId) {
      const q = questions.find((item) => item.id === meta.questionId);
      if (q) stashedQuestionsRef.current.set(q.id, q);
      const nextQ = questions.filter((item) => item.id !== meta.questionId);
      questionsRef.current = nextQ;
      setQuestions(nextQ);
      if (selected === meta.questionId) {
        setSelected(nextQ[0]?.id ?? "");
      }
    }
    setError("");
    markDirty();
  }

  function scrollToOccurrence(occ: FieldOccurrence) {
    onRevealDoc?.();
    setPulsedDomId(occ.domId);
    requestAnimationFrame(() => {
      const el = document.getElementById(occ.domId);
      el?.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
    window.setTimeout(() => {
      setPulsedDomId((cur) => (cur === occ.domId ? "" : cur));
    }, 1200);
  }

  function openCopyDialog() {
    if (savingRef.current) return;
    setError("");
    const stem = initialName.replace(/\.docx$/i, "").trim() || "Document";
    setCopyDialog({
      name: isSimplifiedCopy
        ? `${stem} (simplified)`
        : canSaveInPlace
          ? `${stem} (copy)`
          : `${stem} · Revised`,
      error: "",
    });
  }

  async function handleSave(
    requestedMode: "replace" | "copy" = "copy",
    copyName?: string,
    forceExplicitSave = false,
  ) {
    if (savingRef.current) return;
    setError("");

    if (mode === "revise" && requestedMode === "replace" && !canSaveInPlace) {
      openCopyDialog();
      return;
    }
    const saveMode: "replace" | "copy" =
      mode === "revise" && requestedMode === "replace" && canSaveInPlace
        ? "replace"
        : "copy";
    if (mode === "revise" && saveMode === "copy" && !copyName?.trim()) {
      openCopyDialog();
      return;
    }

    const trimmedName = name.trim().replace(/\.docx$/i, "").trim();
    if (mode === "create" && !trimmedName) {
      setError("Enter a project name before continuing.");
      return;
    }

    const view = viewRef.current;
    if (!view) return;
    const currentDoc = pmToWordDoc(view.state.doc, {
      ...initialDoc,
      margins,
      defaultFont,
    });
    const stats = collectDocFields(currentDoc);
    if (stats.badMarkup) {
      setError(
        "Use simple fields such as {{ first_name }}. Expressions and loops are unsupported.",
      );
      return;
    }
    if (stats.unique.length === 0) {
      setError(
        "Add at least one field before continuing. Use Insert field or type {{ full_name }}.",
      );
      return;
    }

    // Check if any detached placeholder leaves an unused question unresolved
    const activeQIds = new Set(
      activeMetas.map((m) => m.questionId).filter(Boolean),
    );
    const controllerIds = new Set<string>();
    for (const q of questions) {
      if (q.when) controllerIds.add(q.when);
      for (const r of q.default_rules ?? []) controllerIds.add(r.when);
    }
    for (const q of questions) {
      if (!q.prompt.trim()) {
        setError("Enter a label for every question before saving.");
        setSelected(q.id);
        return;
      }
      if (q.id in choiceDrafts || (q.options?.length ?? 0) > 0) {
        const optErr = validateCustomOptions(q.options ?? []);
        if (optErr) {
          setError(`“${q.prompt}”: ${optErr}`);
          setSelected(q.id);
          return;
        }
      }
      const isInterviewChoice =
        q.type === "choice" && (!!q.preset || (q.options?.length ?? 0) >= 2);
      const isInterviewScreen =
        controllerIds.has(q.id) &&
        !fieldMetas.some((m) => m.questionId === q.id);
      if (!activeQIds.has(q.id) && !isInterviewChoice && !isInterviewScreen) {
        if (controllerIds.has(q.id)) {
          setError(
            `“${q.prompt}” controls follow-up questions. Undo or reinsert its field before saving.`,
          );
        } else {
          setError(
            `“${q.prompt}” has no remaining locations in the document. Undo, reinsert its field, or remove the unused question.`,
          );
        }
        return;
      }
    }

    let serialized: ReturnType<typeof serializeWordDoc>;
    try {
      serialized = serializeWordDoc(currentDoc, { requireFields: true });
    } catch (e) {
      setError((e as Error).message);
      return;
    }

    const fieldMap: Record<string, Binding> = {};
    const renames: Record<string, string> = {};
    for (const m of activeMetas) {
      fieldMap[m.name] = m.questionId
        ? { question: m.questionId }
        : { question: "", reason: m.reason ?? "" };
      if (m.originId && m.originName && m.originName !== m.name) {
        renames[m.name] = m.originId;
      }
    }

    const setEditorLocked = (locked: boolean) => {
      savingRef.current = locked;
      const v = viewRef.current;
      if (!v) return;
      v.setProps({
        editable: () => !savingRef.current,
        attributes: {
          role: "textbox",
          "aria-multiline": "true",
          "aria-label": "Word document editor",
          "aria-readonly": locked ? "true" : "false",
          "aria-disabled": locked ? "true" : "false",
          class: locked ? "word-editor-content saving" : "word-editor-content",
        },
      });
    };

    setEditorLocked(true);
    setPicker(null);
    setSaving(true);
    try {
      const saved = await onSave({
        name: trimmedName || initialName,
        blob: serialized.blob,
        bytes: serialized.bytes,
        saveMode: mode === "revise" ? saveMode : undefined,
        copyName: saveMode === "copy" ? copyName : undefined,
        editIntent: resolvedIntent,
        sourceHash: existing?.hash,
        forceExplicitSave,
        meta: {
          renames,
          questions,
          fieldMap,
        },
      });
      if (saved !== false) {
        setDirty(false);
        onDirtyChange?.(false);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setEditorLocked(false);
      setSaving(false);
    }
  }

  function requestCancel() {
    if (saving) return;
    if (dirty) setConfirmDiscard(true);
    else onCancel();
  }

  const filteredQuestions = questions.filter((q) => {
    if (!search.trim()) return true;
    const metasForQ = fieldMetas.filter((m) => m.questionId === q.id);
    return [q.prompt, q.group, ...metasForQ.map((m) => m.name)]
      .join(" ")
      .toLowerCase()
      .includes(search.toLowerCase());
  });

  const unboundActive = activeMetas.filter((m) => !m.questionId);

  return (
    <>
      {copyDialog && (
        <Modal title="Save as copy" close={() => setCopyDialog(null)}>
          <form
            className="ai-body"
            onSubmit={(e) => {
              e.preventDefault();
              const clean = copyDialog.name
                .trim()
                .replace(/\.docx$/i, "")
                .trim();
              if (!clean || clean.includes("/") || clean.includes("\\")) {
                setCopyDialog({
                  ...copyDialog,
                  error:
                    "Enter a copy name (1–94 characters without slashes).",
                });
                return;
              }
              setCopyDialog(null);
              void handleSave("copy", clean);
            }}
          >
            <p>
              {canSaveInPlace
                ? "Create a separate Word document copy in this project. The original document stays unchanged."
                : `${saveInPlaceReason} Create a separate copy so existing links, submissions, approvals and other interviews stay intact.`}
            </p>
            <label>
              Copy name
              <input
                aria-label="Copy name"
                autoFocus
                maxLength={94}
                placeholder="e.g., Appointment letter (v2)"
                value={copyDialog.name}
                onChange={(e) =>
                  setCopyDialog({ name: e.target.value, error: "" })
                }
              />
            </label>
            {copyDialog.error && (
              <div role="alert" className="ai-error">
                {copyDialog.error}
              </div>
            )}
            <div className="row wrap">
              <div className="grow" />
              <button type="button" onClick={() => setCopyDialog(null)}>
                Cancel
              </button>
              <button type="submit" className="primary">
                Save copy
              </button>
            </div>
          </form>
        </Modal>
      )}
      {confirmDiscard && (
        <Modal
          title="Discard unsaved document edits?"
          close={() => setConfirmDiscard(false)}
        >
          <div className="ai-body">
            <p>
              You have unsaved changes to this Word document. Leaving now will
              discard your edits.
            </p>
            <div className="row wrap">
              <div className="grow" />
              <button autoFocus onClick={() => setConfirmDiscard(false)}>
                Keep editing
              </button>
              <button
                className="destructive"
                onClick={() => {
                  setConfirmDiscard(false);
                  setDirty(false);
                  onDirtyChange?.(false);
                  onCancel();
                }}
              >
                Discard changes
              </button>
            </div>
          </div>
        </Modal>
      )}
      <section className="viewer">
        <div
          className="toolbar word-toolbar"
          role="toolbar"
          aria-label="Document formatting"
        >
          <div className="word-tool-group">
            <button
              type="button"
              className="plain"
              aria-label="Undo"
              title="Undo (Ctrl/Cmd+Z)"
              disabled={!toolbarState.canUndo || saving}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => exec(undo)}
            >
              <Undo2 />
            </button>
            <button
              type="button"
              className="plain"
              aria-label="Redo"
              title="Redo (Ctrl/Cmd+Shift+Z)"
              disabled={!toolbarState.canRedo || saving}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => exec(redo)}
            >
              <Redo2 />
            </button>
          </div>
          <span className="word-tool-sep" aria-hidden="true" />
          <select
            aria-label="Text style"
            value={toolbarState.style}
            disabled={saving}
            onChange={(e) =>
              exec(
                setBlockStyle(
                  e.target.value as "paragraph" | "heading1" | "heading2",
                ),
              )
            }
          >
            <option value="paragraph">Paragraph</option>
            <option value="heading1">Heading 1</option>
            <option value="heading2">Heading 2</option>
          </select>
          <select
            aria-label="Font"
            className="word-font-select"
            value={toolbarState.font}
            disabled={saving}
            onChange={(e) => {
              const nextFont = e.target.value;
              const view = viewRef.current;
              if (
                view &&
                view.state.selection.empty &&
                view.state.doc.textContent.length === 0
              ) {
                setDefaultFont(nextFont);
                markDirty();
              }
              exec(setFontFamily(nextFont));
            }}
          >
            {(["Serif", "Sans-serif", "Monospace"] as const).map((cat) => (
              <optgroup key={cat} label={cat}>
                {WORD_FONTS.filter((f) => f.category === cat).map((f) => (
                  <option key={f.name} value={f.name}>
                    {f.name}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
          <select
            aria-label="Font size"
            className="word-size-select"
            value={toolbarState.size}
            disabled={saving}
            onChange={(e) => exec(setFontSize(Number(e.target.value)))}
          >
            {WORD_FONT_SIZES.map((sz) => (
              <option key={sz} value={sz}>
                {sz} pt
              </option>
            ))}
          </select>
          <span className="word-tool-sep" aria-hidden="true" />
          <div className="word-tool-group">
            <button
              type="button"
              className={"plain" + (toolbarState.bold ? " active" : "")}
              aria-label="Bold"
              aria-pressed={toolbarState.bold}
              title="Bold (Ctrl/Cmd+B)"
              disabled={saving}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => exec(toggleMark(wordSchema.marks.strong))}
            >
              <Bold />
            </button>
            <button
              type="button"
              className={"plain" + (toolbarState.italic ? " active" : "")}
              aria-label="Italic"
              aria-pressed={toolbarState.italic}
              title="Italic (Ctrl/Cmd+I)"
              disabled={saving}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => exec(toggleMark(wordSchema.marks.em))}
            >
              <Italic />
            </button>
            <button
              type="button"
              className={"plain" + (toolbarState.underline ? " active" : "")}
              aria-label="Underline"
              aria-pressed={toolbarState.underline}
              title="Underline (Ctrl/Cmd+U)"
              disabled={saving}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => exec(toggleMark(wordSchema.marks.underline))}
            >
              <Underline />
            </button>
          </div>
          <span className="word-tool-sep" aria-hidden="true" />
          <div className="word-tool-group">
            <button
              type="button"
              className={
                "plain" + (toolbarState.align === "left" ? " active" : "")
              }
              aria-label="Align left"
              aria-pressed={toolbarState.align === "left"}
              title="Align left"
              disabled={saving}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => exec(setAlignment("left"))}
            >
              <AlignLeft />
            </button>
            <button
              type="button"
              className={
                "plain" + (toolbarState.align === "center" ? " active" : "")
              }
              aria-label="Align center"
              aria-pressed={toolbarState.align === "center"}
              title="Align center"
              disabled={saving}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => exec(setAlignment("center"))}
            >
              <AlignCenter />
            </button>
            <button
              type="button"
              className={
                "plain" + (toolbarState.align === "right" ? " active" : "")
              }
              aria-label="Align right"
              aria-pressed={toolbarState.align === "right"}
              title="Align right"
              disabled={saving}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => exec(setAlignment("right"))}
            >
              <AlignRight />
            </button>
          </div>
          <span className="word-tool-sep" aria-hidden="true" />
          <div className="word-tool-group">
            <button
              type="button"
              className={
                "plain" + (toolbarState.list === "bullet" ? " active" : "")
              }
              aria-label="Bulleted list"
              aria-pressed={toolbarState.list === "bullet"}
              title="Bulleted list"
              disabled={saving}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => exec(toggleList("bullet"))}
            >
              <List />
            </button>
            <button
              type="button"
              className={
                "plain" + (toolbarState.list === "number" ? " active" : "")
              }
              aria-label="Numbered list"
              aria-pressed={toolbarState.list === "number"}
              title="Numbered list"
              disabled={saving}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => exec(toggleList("number"))}
            >
              <ListOrdered />
            </button>
          </div>
          <span className="word-tool-sep" aria-hidden="true" />
          <button
            type="button"
            className="tinted word-insert-btn"
            disabled={saving}
            onMouseDown={(e) => e.preventDefault()}
            onClick={openInsertPicker}
          >
            <Plus />
            Insert field
          </button>
          <div className="grow" />
          <div className="word-tool-group word-zoom-group">
            <button
              type="button"
              className={"plain" + (showRuler ? " active" : "")}
              aria-label="Toggle ruler"
              aria-pressed={showRuler}
              title="Show or hide page ruler"
              onClick={() => setShowRuler((v) => !v)}
            >
              <Ruler />
            </button>
            <button
              type="button"
              className="plain"
              aria-label="Zoom out"
              disabled={zoom <= 60}
              onClick={() => setZoom(zoom - 20)}
            >
              <Minus />
            </button>
            <span className="word-zoom-label">{zoom}%</span>
            <button
              type="button"
              className="plain"
              aria-label="Zoom in"
              disabled={zoom >= 200}
              onClick={() => setZoom(zoom + 20)}
            >
              <Plus />
            </button>
            <button
              type="button"
              className="plain"
              title="Fit page width"
              aria-label="Fit page width"
              onClick={() => setZoom(100)}
            >
              <Scan />
            </button>
          </div>
        </div>

        {picker && (
          <div
            className="word-picker"
            role="dialog"
            aria-label="Insert field"
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.preventDefault();
                setPicker(null);
                viewRef.current?.focus();
              }
            }}
          >
            <div className="row wrap word-picker-head">
              <div className="row">
                <button
                  type="button"
                  className={picker.tab === "new" ? "tinted" : ""}
                  aria-pressed={picker.tab === "new"}
                  onClick={() =>
                    setPicker({ ...picker, tab: "new", error: "" })
                  }
                >
                  New question
                </button>
                <button
                  type="button"
                  className={picker.tab === "reuse" ? "tinted" : ""}
                  aria-pressed={picker.tab === "reuse"}
                  disabled={questions.length === 0}
                  onClick={() =>
                    setPicker({
                      ...picker,
                      tab: "reuse",
                      reuseId: picker.reuseId || questions[0]?.id || "",
                      error: "",
                    })
                  }
                >
                  Reuse question ({questions.length})
                </button>
              </div>
              <div className="grow" />
              {picker.selectedText && (
                <small className="word-picker-hint">
                  Replaces “{picker.selectedText.slice(0, 32)}
                  {picker.selectedText.length > 32 ? "…" : ""}”
                </small>
              )}
              <button
                type="button"
                className="plain"
                aria-label="Close insert field"
                onClick={() => {
                  setPicker(null);
                  viewRef.current?.focus();
                }}
              >
                <X />
              </button>
            </div>
            {picker.tab === "new" ? (
              <form
                className="word-picker-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  submitInsertPicker();
                }}
              >
                <div className="word-picker-grid">
                  <label>
                    Question label
                    <input
                      autoFocus
                      maxLength={200}
                      placeholder="e.g., Clinic name"
                      value={picker.label}
                      onChange={(e) => {
                        const nextLabel = e.target.value;
                        const existingNames = new Set(
                          fieldMetas.map((m) => m.name),
                        );
                        setPicker({
                          ...picker,
                          label: nextLabel,
                          placeholder: picker.placeholderEdited
                            ? picker.placeholder
                            : nextLabel.trim()
                              ? suggestPlaceholderName(nextLabel, existingNames)
                              : "",
                          error: "",
                        });
                      }}
                    />
                  </label>
                  <label>
                    Placeholder name
                    <input
                      maxLength={80}
                      placeholder="clinic_name"
                      value={picker.placeholder}
                      onChange={(e) =>
                        setPicker({
                          ...picker,
                          placeholder: e.target.value,
                          placeholderEdited: true,
                          error: "",
                        })
                      }
                    />
                  </label>
                  <label>
                    Answer type
                    <select
                      aria-label="Answer type"
                      value={picker.answerType}
                      onChange={(e) => {
                        const answerType = e.target.value as Format | "choice";
                        const keepTransform =
                          answerType === "text" ||
                          answerType === "email" ||
                          answerType === "choice";
                        setPicker({
                          ...picker,
                          answerType,
                          transform: keepTransform ? picker.transform : "",
                          defaultValue: "",
                          defaultToday: false,
                          error: "",
                        });
                      }}
                    >
                      {Object.entries(types)
                        .filter(([k]) => k !== "check")
                        .map(([k, v]) => (
                          <option key={k} value={k}>
                            {v}
                          </option>
                        ))}
                    </select>
                  </label>
                  {picker.answerType === "choice" && (
                    <label>
                      Options source
                      <PresetSelect
                        ariaLabel="Options source"
                        value={picker.choiceSource}
                        allowFreeText={false}
                        jurisdiction={existing?.jurisdiction}
                        catalog={presets}
                        onChange={(next) =>
                          setPicker({
                            ...picker,
                            choiceSource: next,
                            defaultValue: "",
                            error: "",
                          })
                        }
                      />
                    </label>
                  )}
                  {(picker.answerType === "text" ||
                    picker.answerType === "email" ||
                    picker.answerType === "choice") && (
                    <TextTransformSelect
                      value={picker.transform}
                      onChange={(transform) =>
                        setPicker({ ...picker, transform, error: "" })
                      }
                    />
                  )}
                  {(() => {
                    const pickerOptions =
                      picker.answerType === "choice"
                        ? picker.choiceSource === "__custom__"
                          ? parseCustomOptions(picker.rawOptions)
                          : (presets?.options[picker.choiceSource] ?? [])
                        : undefined;
                    if (
                      picker.answerType === "choice" &&
                      (!pickerOptions || pickerOptions.length === 0)
                    ) {
                      return null;
                    }
                    return (
                      <DefaultValueInput
                        type="text"
                        format={
                          picker.answerType === "choice"
                            ? "text"
                            : picker.answerType
                        }
                        options={pickerOptions}
                        value={picker.defaultValue}
                        defaultToday={picker.defaultToday}
                        onChange={({ default: d, default_today }) =>
                          setPicker({
                            ...picker,
                            defaultValue: typeof d === "string" ? d : "",
                            defaultToday: default_today,
                            error: "",
                          })
                        }
                      />
                    );
                  })()}
                </div>
                {picker.answerType === "choice" && (
                  <div className="word-picker-choice">
                    {picker.choiceSource === "__custom__" ? (
                      <label>
                        Options (one per line)
                        <textarea
                          aria-label="Options (one per line)"
                          rows={3}
                          placeholder={"Yesterday\nToday\nTomorrow"}
                          value={picker.rawOptions}
                          onChange={(e) => {
                            const rawOptions = e.target.value;
                            const nextOpts = parseCustomOptions(rawOptions);
                            setPicker({
                              ...picker,
                              rawOptions,
                              defaultValue: nextOpts.includes(
                                picker.defaultValue,
                              )
                                ? picker.defaultValue
                                : "",
                              error: "",
                            });
                          }}
                        />
                        {(() => {
                          const parsed = parseCustomOptions(picker.rawOptions);
                          const optErr = picker.rawOptions.trim()
                            ? validateCustomOptions(parsed)
                            : "";
                          return (
                            <small className={optErr ? "choice-err" : ""}>
                              {optErr ||
                                (parsed.length
                                  ? `${parsed.length} options`
                                  : "Enter at least two options, one per line.")}
                            </small>
                          );
                        })()}
                      </label>
                    ) : (
                      (() => {
                        const presetItems =
                          presets?.options[picker.choiceSource] ?? [];
                        return (
                          <div className="choice-preview">
                            <small>
                              {presetItems.length} built-in options:{" "}
                              {presetItems.slice(0, 6).join(", ")}
                              {presetItems.length > 6 ? "…" : ""}
                            </small>
                            <button
                              type="button"
                              className="plain org-preview-link"
                              onClick={() =>
                                setPicker({
                                  ...picker,
                                  choiceSource: "__custom__",
                                  rawOptions: presetItems.join("\n"),
                                  error: "",
                                })
                              }
                            >
                              Customize list
                            </button>
                          </div>
                        );
                      })()
                    )}
                  </div>
                )}
                {picker.error && (
                  <div role="alert" className="ai-error word-picker-err">
                    {picker.error}
                    {fieldMetas.some(
                      (m) => m.name === picker.placeholder.trim(),
                    ) && (
                      <button
                        type="button"
                        className="plain org-preview-link"
                        onClick={() => {
                          const match = fieldMetas.find(
                            (m) => m.name === picker.placeholder.trim(),
                          );
                          if (match?.questionId) {
                            setPicker({
                              ...picker,
                              tab: "reuse",
                              reuseId: match.questionId,
                              error: "",
                            });
                          }
                        }}
                      >
                        Reuse existing question
                      </button>
                    )}
                  </div>
                )}
                <div className="row wrap">
                  <div className="grow" />
                  <button
                    type="button"
                    onClick={() => {
                      setPicker(null);
                      viewRef.current?.focus();
                    }}
                  >
                    Cancel
                  </button>
                  <button type="submit" className="primary">
                    Insert
                  </button>
                </div>
              </form>
            ) : (
              <div className="word-picker-reuse">
                <div className="word-reuse-list">
                  {questions.map((q) => {
                    const metas = fieldMetas.filter(
                      (m) => m.questionId === q.id,
                    );
                    const count = metas.reduce(
                      (sum, m) => sum + countForName(m.name),
                      0,
                    );
                    return (
                      <button
                        type="button"
                        key={q.id}
                        className={
                          "word-reuse-item" +
                          (picker.reuseId === q.id ? " active" : "")
                        }
                        onClick={() => {
                          setPicker({ ...picker, reuseId: q.id, error: "" });
                        }}
                        onDoubleClick={() => {
                          picker.reuseId = q.id;
                          submitInsertPicker();
                        }}
                      >
                        <span className="grow">
                          <b>{q.prompt}</b>
                          {metas.length > 0 && (
                            <small>
                              {metas.map((m) => m.name).join(", ")}
                            </small>
                          )}
                        </span>
                        <em>
                          <Link2 />
                          {count}
                        </em>
                      </button>
                    );
                  })}
                </div>
                {picker.error && (
                  <div role="alert" className="ai-error word-picker-err">
                    {picker.error}
                  </div>
                )}
                <div className="row wrap">
                  <div className="grow" />
                  <button
                    type="button"
                    onClick={() => {
                      setPicker(null);
                      viewRef.current?.focus();
                    }}
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    className="primary"
                    disabled={!picker.reuseId}
                    onClick={submitInsertPicker}
                  >
                    Insert
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        <div
          className="canvas"
          onClick={(e) => {
            if (e.target === e.currentTarget) viewRef.current?.focus();
          }}
        >
          {showRuler && (
            <WordRuler
              zoom={zoom}
              margins={margins}
              indentLeft={toolbarState.indentLeft}
              indentRight={toolbarState.indentRight}
              firstLineIndent={toolbarState.firstLineIndent}
              inList={Boolean(toolbarState.list)}
              disabled={saving}
              onChangeMargins={(next) => {
                if (savingRef.current) return;
                setMargins(next);
                markDirty();
              }}
              onChangeIndents={(patch) => {
                if (savingRef.current) return;
                const view = viewRef.current;
                if (!view) return;
                setParagraphIndents(patch)(view.state, view.dispatch);
              }}
              onGuideChange={setGuideInches}
            />
          )}
          <div
            className="paper word-editor-paper"
            style={{ width: zoom + "%", maxWidth: zoom * 8 }}
          >
            {guideInches !== null && (
              <div
                aria-hidden="true"
                className="word-ruler-guide"
                style={{ left: `${(guideInches / PAGE_WIDTH_IN) * 100}%` }}
              />
            )}
            <div
              ref={editorHostRef}
              className="word-editor-sheet"
              style={
                {
                  fontSize: zoom * 0.18,
                  fontFamily:
                    cssFontFamily(defaultFont) ?? DEFAULT_WORD_FONT.cssFamily,
                  paddingLeft: `${(margins.left / PAGE_WIDTH_IN) * 100}%`,
                  paddingRight: `${(margins.right / PAGE_WIDTH_IN) * 100}%`,
                  "--page-printable": String(
                    Math.max(1.5, PAGE_WIDTH_IN - margins.left - margins.right),
                  ),
                } as React.CSSProperties
              }
            />
          </div>
        </div>

        <div className="legend">
          <i />
          Linked
          <i />
          Selected
          <i />
          Blank or unassigned
          <div className="grow" />
          <small>
            {warnings.length
              ? warnings[0]
              : "Click anywhere to write · Use Insert field or type {{ name }}"}
          </small>
        </div>
      </section>

      <section className="panel word-editor-panel">
        {mode === "create" && (
          <label className="word-project-name">
            Project name
            <input
              aria-label="Project name"
              maxLength={94}
              placeholder="Appointment letter"
              value={name}
              disabled={saving}
              onChange={(e) => {
                setName(e.target.value);
                onNameChange?.(e.target.value);
                setError("");
                markDirty();
              }}
            />
          </label>
        )}

        <div className="row wrap">
          <h2>Questions</h2>
          <em>{questions.length}</em>
          <div className="grow" />
          <button
            type="button"
            className="tinted"
            disabled={saving}
            onClick={openInsertPicker}
          >
            <Plus />
            Insert field
          </button>
        </div>
        <p className="word-counts">
          {questions.length}{" "}
          {questions.length === 1 ? "question" : "questions"} · {totalLocations}{" "}
          {totalLocations === 1 ? "location" : "locations"}
          {mode === "revise" &&
            !canSaveInPlace &&
            " · Saving creates a separate copy."}
        </p>

        {warnings.length > 0 && (
          <div className="card word-preserve-note">
            {warnings.map((w) => (
              <p key={w}>{w}</p>
            ))}
          </div>
        )}

        {detachedMetas.map((meta) => {
          const q = questions.find((item) => item.id === meta.questionId);
          const otherActive = activeMetas.filter(
            (m) => m.questionId === meta.questionId && m.key !== meta.key,
          );
          const dependents = q
            ? questions.filter(
                (item) =>
                  item.when === q.id ||
                  (item.default_rules ?? []).some((r) => r.when === q.id),
              )
            : [];
          const isChoice =
            !!q &&
            q.type === "choice" &&
            (!!q.preset || (q.options?.length ?? 0) >= 2);
          const canRemoveQuestion =
            !!q &&
            otherActive.length === 0 &&
            dependents.length === 0 &&
            !isChoice;

          return (
            <div
              key={meta.key}
              className="notice word-detached-notice"
              role="status"
            >
              <b>
                <AlertTriangle /> Placeholder removed · {meta.name}
              </b>
              {!q ? (
                <div>
                  No remaining occurrences of <code>{meta.name}</code> in this
                  document.
                </div>
              ) : otherActive.length > 0 ? (
                <div>
                  “{q.prompt}” is still linked to{" "}
                  {otherActive.map((m) => m.name).join(", ")}. Removing this
                  placeholder keeps the question and its other fields intact.
                </div>
              ) : dependents.length > 0 ? (
                <div>
                  “{q.prompt}” controls{" "}
                  {dependents.map((d) => `“${d.prompt}”`).join(", ")}. Undo or
                  reinsert this field to preserve those show-if rules.
                </div>
              ) : isChoice ? (
                <div>
                  “{q.prompt}” has no document locations left, but stays
                  protected as an interview-only choice question.
                </div>
              ) : (
                <div>
                  The last location for “{q.prompt}” was removed. Undo, reinsert
                  it, or explicitly remove the unused question.
                </div>
              )}
              <div className="row wrap">
                <button
                  type="button"
                  disabled={!toolbarState.canUndo || saving}
                  onClick={() => exec(undo)}
                >
                  <RotateCcw /> Undo
                </button>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => insertFieldToken(meta.name, meta.key)}
                >
                  Reinsert {meta.name}
                </button>
                {canRemoveQuestion ? (
                  <button
                    type="button"
                    className="destructive"
                    disabled={saving}
                    onClick={() => dismissDetachedMeta(meta, true)}
                  >
                    <Trash2 /> Remove unused question
                  </button>
                ) : (
                  (otherActive.length > 0 || isChoice || !q) && (
                    <button
                      type="button"
                      disabled={saving}
                      onClick={() => dismissDetachedMeta(meta, false)}
                    >
                      {isChoice ? "Keep interview-only" : "Keep other fields"}
                    </button>
                  )
                )}
              </div>
            </div>
          );
        })}

        {questions.length > 3 && (
          <div className="search">
            <Search />
            <input
              aria-label="Search questions"
              placeholder="Search questions or fields"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
        )}

        {unboundActive.length > 0 && (
          <details>
            <summary>{unboundActive.length} blank or unassigned</summary>
            {unboundActive.map((m) => (
              <div className="blankitem" key={m.key}>
                {m.name} · {countForName(m.name)}{" "}
                {countForName(m.name) === 1 ? "location" : "locations"}
                <small>{m.reason || "Left blank"}</small>
              </div>
            ))}
          </details>
        )}

        {filteredQuestions.length === 0 ? (
          <div className="card word-empty-questions">
            <b>{questions.length ? "No matching questions." : "No fields yet"}</b>
            <p>
              {questions.length
                ? "Try a different search term."
                : "Write your document on the left, then select text or place your caret and click Insert field to add your first interview question."}
            </p>
          </div>
        ) : (
          filteredQuestions.map((q, i) => {
            const qMetas = fieldMetas.filter((m) => m.questionId === q.id);
            const qOccs = qMetas.flatMap((m) => occsByName.get(m.name) ?? []);
            const preservedCount = qMetas.reduce(
              (sum, m) => sum + (preservedCounts.get(m.name) ?? 0),
              0,
            );
            const totalForQ = qOccs.length + preservedCount;
            const isSelected = q.id === selected;

            return (
              <div key={q.id}>
                {q.group !== filteredQuestions[i - 1]?.group && (
                  <h4>{q.group}</h4>
                )}
                <div
                  className={"question " + (isSelected ? "selected" : "")}
                >
                  <button
                    type="button"
                    className="qtitle"
                    onClick={() => setSelected(q.id)}
                  >
                    {q.type === "check" ? (
                      <SquareCheckBig />
                    ) : q.type === "choice" || q.preset || q.options?.length ? (
                      <ListChecks />
                    ) : (
                      <Type />
                    )}
                    <span className="grow">
                      {q.prompt || "Untitled question"}
                      {q.required ? " *" : ""}
                    </span>
                    {q.preset ? (
                      <small>{presetLabel(q.preset, presets)}</small>
                    ) : q.options?.length ? (
                      <small>{q.options.length} choices</small>
                    ) : (
                      q.format !== "text" && <small>{q.format}</small>
                    )}
                    {defaultBadge(q) && <small>{defaultBadge(q)}</small>}
                    {!!q.default_rules?.length && <small>Default rules</small>}
                    {q.when && <small>Conditional</small>}
                    {totalForQ > 0 && (
                      <em>
                        <Link2 />
                        {totalForQ}
                      </em>
                    )}
                    <ChevronRight />
                  </button>
                  {isSelected && (
                    <div className="expanded word-q-edit">
                      {qOccs.map((occ) => (
                        <button
                          type="button"
                          className="dest"
                          key={occ.domId}
                          onClick={() => scrollToOccurrence(occ)}
                        >
                          <span>#{occ.index + 1}</span>
                          {occ.name}
                        </button>
                      ))}
                      {preservedCount > 0 && (
                        <small className="word-preserved-occ">
                          +{preservedCount} in preserved table, header or footer
                        </small>
                      )}
                      <label>
                        Question label
                        <input
                          aria-label="Question label"
                          maxLength={200}
                          value={q.prompt}
                          disabled={saving}
                          onChange={(e) =>
                            updateQuestion(q.id, { prompt: e.target.value })
                          }
                        />
                      </label>
                      {q.type === "text" &&
                        (() => {
                          const isCustomChoice =
                            q.id in choiceDrafts ||
                            (!q.preset && (q.options?.length ?? 0) > 0);
                          const isChoiceMode = isCustomChoice || Boolean(q.preset);
                          const answerTypeValue: Format | "choice" = isChoiceMode
                            ? "choice"
                            : q.format;
                          const choiceSourceVal = isCustomChoice
                            ? "__custom__"
                            : (q.preset ?? "");
                          const rawText =
                            q.id in choiceDrafts
                              ? choiceDrafts[q.id]
                              : (q.options ?? []).join("\n");
                          const parsedOpts = parseCustomOptions(rawText);
                          const optErr = isCustomChoice
                            ? validateCustomOptions(parsedOpts)
                            : "";
                          const presetItems =
                            q.preset && !isCustomChoice
                              ? (presets?.options[q.preset] ?? [])
                              : [];
                          const pruneForOptions = (
                            opts: string[],
                          ): Partial<Question> => ({
                            default:
                              typeof q.default === "string" &&
                              opts.includes(q.default)
                                ? q.default
                                : "",
                            default_today: false,
                            default_rules: (q.default_rules ?? []).map((r) =>
                              typeof r.value === "string" &&
                              r.value &&
                              !opts.includes(r.value)
                                ? { ...r, value: "" }
                                : r,
                            ),
                          });
                          return (
                            <>
                              <label>
                                Answer type
                                <select
                                  aria-label="Answer type"
                                  value={answerTypeValue}
                                  disabled={saving}
                                  onChange={(e) => {
                                    const nextType = e.target.value as
                                      | Format
                                      | "choice";
                                    if (nextType === "choice") {
                                      const existingOpts = q.options ?? [];
                                      setChoiceDrafts((prev) => ({
                                        ...prev,
                                        [q.id]: existingOpts.join("\n"),
                                      }));
                                      updateQuestion(q.id, {
                                        format: "text",
                                        preset: "",
                                        options: existingOpts,
                                        default: "",
                                        default_today: false,
                                        default_rules: [],
                                      });
                                    } else {
                                      setChoiceDrafts((prev) => {
                                        const copy = { ...prev };
                                        delete copy[q.id];
                                        return copy;
                                      });
                                      updateQuestion(q.id, {
                                        format: nextType,
                                        transform:
                                          nextType === "text" ||
                                          nextType === "email"
                                            ? q.transform ?? ""
                                            : "",
                                        preset: "",
                                        options: [],
                                        default: "",
                                        default_today: false,
                                        default_rules: [],
                                      });
                                    }
                                  }}
                                >
                                  {Object.entries(types)
                                    .filter(([k]) => k !== "check")
                                    .map(([k, v]) => (
                                      <option key={k} value={k}>
                                        {v}
                                      </option>
                                    ))}
                                </select>
                              </label>
                              {isChoiceMode && (
                                <div className="choice-config">
                                  <label>
                                    Options source
                                    <PresetSelect
                                      ariaLabel="Options source"
                                      value={choiceSourceVal}
                                      allowFreeText={false}
                                      jurisdiction={existing?.jurisdiction}
                                      catalog={presets}
                                      disabled={saving}
                                      onChange={(next) => {
                                        if (next === "__custom__") {
                                          const initOpts = q.options ?? [];
                                          setChoiceDrafts((prev) => ({
                                            ...prev,
                                            [q.id]: initOpts.join("\n"),
                                          }));
                                          updateQuestion(q.id, {
                                            preset: "",
                                            options: initOpts,
                                            ...pruneForOptions(initOpts),
                                          });
                                        } else {
                                          setChoiceDrafts((prev) => {
                                            const copy = { ...prev };
                                            delete copy[q.id];
                                            return copy;
                                          });
                                          const nextOpts =
                                            presets?.options[next] ?? [];
                                          updateQuestion(q.id, {
                                            preset: next,
                                            options: [],
                                            ...pruneForOptions(nextOpts),
                                          });
                                        }
                                      }}
                                    />
                                  </label>
                                  {isCustomChoice ? (
                                    <label>
                                      Options (one per line)
                                      <textarea
                                        aria-label="Multiple-choice options"
                                        rows={4}
                                        disabled={saving}
                                        placeholder={"Yesterday\nToday\nTomorrow"}
                                        value={rawText}
                                        onChange={(e) => {
                                          const raw = e.target.value;
                                          const nextOpts =
                                            parseCustomOptions(raw);
                                          setChoiceDrafts((prev) => ({
                                            ...prev,
                                            [q.id]: raw,
                                          }));
                                          updateQuestion(q.id, {
                                            preset: "",
                                            options: nextOpts,
                                            ...pruneForOptions(nextOpts),
                                          });
                                        }}
                                      />
                                      <small
                                        className={optErr ? "choice-err" : ""}
                                      >
                                        {optErr || `${parsedOpts.length} options`}
                                      </small>
                                    </label>
                                  ) : (
                                    presetItems.length > 0 && (
                                      <div className="choice-preview">
                                        <small>
                                          {presetItems.length} options:{" "}
                                          {presetItems.slice(0, 5).join(", ")}
                                          {presetItems.length > 5 ? "…" : ""}
                                        </small>
                                        <button
                                          type="button"
                                          className="plain org-preview-link"
                                          disabled={saving}
                                          onClick={() => {
                                            setChoiceDrafts((prev) => ({
                                              ...prev,
                                              [q.id]: presetItems.join("\n"),
                                            }));
                                            updateQuestion(q.id, {
                                              preset: "",
                                              options: [...presetItems],
                                            });
                                          }}
                                        >
                                          Customize list
                                        </button>
                                      </div>
                                    )
                                  )}
                                </div>
                              )}
                              {(isChoiceMode ||
                                q.format === "text" ||
                                q.format === "email") && (
                                <TextTransformSelect
                                  value={q.transform}
                                  disabled={saving}
                                  onChange={(transform) =>
                                    updateQuestion(q.id, { transform })
                                  }
                                />
                              )}
                            </>
                          );
                        })()}
                      {(() => {
                        const qOpts = questionOptions(q, [], presets);
                        const awaitingChoiceOpts =
                          q.id in choiceDrafts && qOpts.length === 0;
                        if (awaitingChoiceOpts) return null;
                        return (
                          <DefaultValueInput
                            type={q.type}
                            format={q.format}
                            options={qOpts}
                            value={q.default ?? ""}
                            defaultToday={Boolean(q.default_today)}
                            disabled={saving}
                            onChange={(patch) => updateQuestion(q.id, patch)}
                          />
                        );
                      })()}
                      {!!q.default_rules?.length && (
                        <div className="default-rules-readonly">
                          {q.default_rules.map((rule, rIdx) => (
                            <small key={rIdx}>
                              {describeDefaultRule(rule, q, questions)}
                            </small>
                          ))}
                          <small>Edit conditional defaults in Map fields.</small>
                        </div>
                      )}
                      <label className="check">
                        <input
                          type="checkbox"
                          checked={q.required}
                          disabled={saving}
                          onChange={(e) =>
                            updateQuestion(q.id, { required: e.target.checked })
                          }
                        />
                        Required
                      </label>
                      {qMetas
                        .filter((m) => countForName(m.name) > 0)
                        .map((m) => {
                          const draftVal = renameInputs[m.key] ?? m.name;
                          const changed = draftVal.trim() !== m.name;
                          return (
                            <div className="word-rename-box" key={m.key}>
                              <label>
                                Placeholder name
                                <div className="row">
                                  <input
                                    aria-label={
                                      qMetas.length > 1
                                        ? `Placeholder name for ${m.name}`
                                        : "Placeholder name"
                                    }
                                    maxLength={80}
                                    value={draftVal}
                                    disabled={saving}
                                    onChange={(e) => {
                                      setRenameInputs((prev) => ({
                                        ...prev,
                                        [m.key]: e.target.value,
                                      }));
                                      setRenameErrors((prev) => ({
                                        ...prev,
                                        [m.key]: "",
                                      }));
                                    }}
                                    onKeyDown={(e) => {
                                      if (e.key === "Enter") {
                                        e.preventDefault();
                                        renamePlaceholder(m, draftVal);
                                      }
                                    }}
                                  />
                                  <button
                                    type="button"
                                    disabled={saving || !changed}
                                    onClick={() =>
                                      renamePlaceholder(m, draftVal)
                                    }
                                  >
                                    Rename
                                  </button>
                                </div>
                              </label>
                              {renameErrors[m.key] && (
                                <div role="alert" className="ai-error">
                                  {renameErrors[m.key]}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      <div className="row wrap">
                        {qMetas.length > 0 && (
                          <button
                            type="button"
                            disabled={saving}
                            onClick={() =>
                              insertFieldToken(qMetas[0].name, qMetas[0].key)
                            }
                          >
                            <Plus />
                            Insert at caret
                          </button>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            );
          })
        )}

        <div className="word-editor-footer">
          {mode === "revise" && !canSaveInPlace && saveInPlaceReason && (
            <small className="word-copy-only-note">
              {saveInPlaceReason} Save edits as a separate copy.
            </small>
          )}
          {saveReconciliation && (
            <div role="alert" className="ai-error word-save-reconcile">
              <div className="row">
                <AlertCircle />
                <span>{saveReconciliation.message}</span>
              </div>
              <div className="row wrap">
                {saveReconciliation.savedProjectId && (
                  <a
                    className="button"
                    href={`/#${saveReconciliation.savedProjectId}`}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {saveReconciliation.checkLabel}
                  </a>
                )}
                <button
                  type="button"
                  className="primary"
                  disabled={saving}
                  onClick={() =>
                    void handleSave(
                      saveReconciliation.pendingMode,
                      saveReconciliation.pendingCopyName,
                      true,
                    )
                  }
                >
                  {saveReconciliation.saveLabel}
                </button>
                {saveReconciliation.pendingMode === "replace" && (
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => {
                      onDismissReconciliation?.();
                      openCopyDialog();
                    }}
                  >
                    Save as copy…
                  </button>
                )}
              </div>
            </div>
          )}
          {error && (
            <div role="alert" className="ai-error word-save-error">
              <AlertCircle />
              <span>{error}</span>
            </div>
          )}
          <div className="actions word-editor-actions">
            <button type="button" disabled={saving} onClick={requestCancel}>
              Cancel
            </button>
            {mode === "create" ? (
              <button
                type="button"
                className="primary"
                disabled={saving}
                onClick={() => void handleSave("copy")}
              >
                {saving ? "Saving…" : "Continue to Map fields"}
                {!saving && <ArrowRight />}
              </button>
            ) : canSaveInPlace ? (
              <>
                <button
                  type="button"
                  disabled={saving}
                  onClick={openCopyDialog}
                >
                  Save as copy…
                </button>
                <button
                  type="button"
                  className="primary"
                  disabled={saving}
                  onClick={() => void handleSave("replace")}
                >
                  {saving ? "Saving…" : "Save"}
                </button>
              </>
            ) : (
              <button
                type="button"
                className="primary"
                disabled={saving}
                onClick={openCopyDialog}
              >
                {saving ? "Saving…" : "Save as copy…"}
              </button>
            )}
          </div>
        </div>
      </section>
    </>
  );
}
