import { SignOut } from "./OwnerGate";
import { useState, useRef, type ReactNode, type PointerEvent } from "react";
import {
  ChevronLeft,
  ArrowLeft,
  ChevronRight,
  ScanLine,
  Sparkles,
  Type,
  SquareCheckBig,
  Trash2,
  ArrowRight,
  FolderOpen,
  Undo2,
  Plus,
  Minus,
  MousePointer2,
} from "lucide-react";
import { api, rowsOf, intersects, type Placement, type Project } from "./types";

import { types } from "./SmartMapping";
import { LocateField } from "./LocateField";

type Props = {
  p: Project;
  editing?: { source: Project; focus: number; cancel: () => void };
  brand: ReactNode;
  manage: () => void;
  open: (p: Project) => void;
  run: (name: string, fn: () => Promise<void>) => Promise<void>;
};
const clamp = (n: number, min = 0, max = 1) => Math.max(min, Math.min(max, n));
type Gesture = {
  x: number;
  y: number;
  index: number;
  mode: "draw" | "move" | "resize";
  initial: number[];
  line: number;
};
export function FieldDesigner({ p, brand, manage, open, run, editing }: Props) {
  const [locating, setLocating] = useState<"one" | "page">();
  const [page, setPage] = useState(
    editing ? (p.layout[editing.focus]?.page ?? 1) : 1,
  );
  const [items, setItems] = useState<Placement[]>(p.layout ?? []);
  const [index, select] = useState(editing?.focus ?? -1);
  const [tool, setTool] = useState<"text" | "check" | "select">("text");
  const [message, setMessage] = useState("");
  const [zoom, setZoom] = useState(100);
  const [history, setHistory] = useState<Placement[][]>([]);
  const gesture = useRef<Gesture | null>(null);
  const paper = useRef<HTMLDivElement>(null);
  const url = "projects/" + p.id;
  const selected = items[index];
  const onPage = items
    .map((v, i) => ({ v, i }))
    .filter(({ v }) => v.page === page);
  const count = items.reduce((sum, f) => sum + rowsOf(f).length, 0);
  const following =
    selected?.type === "text"
      ? onPage
          .filter(({ v, i }) => {
            const last = rowsOf(selected).at(-1)!;
            return (
              i !== index &&
              v.type === "text" &&
              v.box[1] >= last[1] + last[3] - 0.00001 &&
              rowsOf(v).length + rowsOf(selected).length <= 80
            );
          })
          .sort((a, b) => a.v.box[1] - b.v.box[1])
      : [];
  function join(other: number) {
    checkpoint();
    setItems(
      items
        .map((v, i) =>
          i === index
            ? { ...v, lines: [...(v.lines ?? []), ...rowsOf(items[other])] }
            : v,
        )
        .filter((_, i) => i !== other),
    );
    select(other < index ? index - 1 : index);
    setMessage("Lines joined. The interview will ask for one answer.");
  }
  function split() {
    checkpoint();
    const separate = rowsOf(selected).map((box, i) => ({
      page,
      type: "text" as const,
      box,
      label: i ? "Text line " + (i + 1) : selected.label,
      origin: i ? undefined : selected.origin,
    }));
    setItems([
      ...items.slice(0, index),
      ...separate,
      ...items.slice(index + 1),
    ]);
    setMessage("Lines separated. Check each label before creating the copy.");
  }
  function changeType(type: Placement["type"]) {
    if (!selected || selected.type === type) return;
    checkpoint();
    if (type !== "check" && selected.type !== "check") {
      change(index, { type });
      return;
    }
    const [x, y, w, h] = selected.box;
    const rect = paper.current!.getBoundingClientRect();
    const ratio =
      rect.height && rect.width ? rect.height / rect.width : 792 / 612;
    const width =
      type === "check"
        ? Math.min(w, h * ratio, 0.028)
        : Math.max(w, type === "date" ? 0.15 : 0.2);
    const height = type === "check" ? width / ratio : Math.max(h, 0.019);
    change(index, {
      type,
      box: [clamp(x, 0, 1 - width), clamp(y, 0, 1 - height), width, height],
    });
    setMessage("Check the size and position of the converted field.");
  }
  function checkpoint() {
    setHistory((h) => [...h.slice(-24), items]);
  }
  function change(i: number, patch: Partial<Placement>) {
    setItems((prev) =>
      prev.map((item, j) => (i === j ? { ...item, ...patch } : item)),
    );
  }
  function go(n: number) {
    setPage(n);
    select(-1);
    setMessage("");
    paper.current?.parentElement?.scrollTo(0, 0);
  }
  function reveal() {
    const current = paper.current?.querySelector(".chosen");
    current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  function coords(e: PointerEvent) {
    const rect = paper.current!.getBoundingClientRect();
    return [
      clamp((e.clientX - rect.left) / rect.width),
      clamp((e.clientY - rect.top) / rect.height),
      rect.width / rect.height,
    ];
  }
  function down(
    e: PointerEvent,
    i = -1,
    mode: Gesture["mode"] = "draw",
    line = 0,
  ) {
    if (e.button !== 0 || gesture.current) return;
    e.preventDefault();
    e.stopPropagation();
    if (i < 0 && tool === "select") {
      select(-1);
      return;
    }
    const [x, y, ratio] = coords(e);
    checkpoint();
    let initial = items[i] && rowsOf(items[i])[line];
    if (i < 0) {
      const w = tool === "check" ? 0.022 : 0.24,
        h = tool === "check" ? w * ratio : 0.026;
      initial = [clamp(x, 0, 1 - w), clamp(y, 0, 1 - h), w, h];
      i = items.length;
      setItems([
        ...items,
        {
          type: tool === "check" ? "check" : "text",
          page,
          box: initial,
          label: (tool === "check" ? "Checkbox " : "Text field ") + (i + 1),
        },
      ]);
    }
    select(i);
    gesture.current = { x, y, index: i, mode, initial, line };
    paper.current!.setPointerCapture(e.pointerId);
  }
  function move(e: PointerEvent) {
    const g = gesture.current;
    if (!g) return;
    const [x, y, ratio] = coords(e);
    const [a, b, w, h] = g.initial;
    const dx = x - g.x,
      dy = y - g.y;
    function update(box: number[]) {
      if (!g) return;
      const lines = items[g.index]?.lines;
      if (lines?.length) {
        const all = rowsOf(items[g.index]);
        const prev = all[g.line - 1],
          next = all[g.line + 1];
        const lower = prev ? prev[1] + prev[3] : 0,
          upper = next?.[1] ?? 1;
        if (g.mode === "move") box[1] = clamp(box[1], lower, upper - box[3]);
        else box[3] = Math.min(box[3], upper - box[1]);
      }
      if (!g.line) change(g.index, { box });
      else
        change(g.index, {
          lines: lines?.map((b, k) => (k === g.line - 1 ? box : b)),
        });
    }
    if (g.mode === "move") {
      update([clamp(a + dx, 0, 1 - w), clamp(b + dy, 0, 1 - h), w, h]);
      return;
    }
    if (g.mode === "draw" && Math.abs(dx) + Math.abs(dy) < 0.008) return;
    const left = g.mode === "draw" ? Math.min(g.x, x) : a,
      top = g.mode === "draw" ? Math.min(g.y, y) : b;
    let width = clamp(
      g.mode === "draw" ? Math.abs(dx) : w + dx,
      0.012,
      1 - left,
    );
    let height = clamp(
      g.mode === "draw" ? Math.abs(dy) : h + dy,
      0.012,
      1 - top,
    );
    if (items[g.index]?.type === "check") {
      width = Math.min(
        Math.max(width, height / ratio),
        1 - left,
        (1 - top) / ratio,
      );
      height = width * ratio;
    }
    update([
      Math.min(left, 1 - width),
      Math.min(top, 1 - height),
      width,
      height,
    ]);
  }
  function detect() {
    run("Reading page " + page + " locally", async () => {
      const result = await api<{
        items: Placement[];
        method: string;
        warning: string;
      }>(url + "/detect", { page, revision: p.revision });
      const additions = result.items.filter(
        (item) => !items.some((other) => intersects(item, other)),
      );
      if (additions.length) {
        checkpoint();
        setItems([...items, ...additions]);
        select(items.length);
      }
      setMessage(
        result.method +
          " · " +
          additions.length +
          " new fields. " +
          (result.warning ||
            "Check labels and position before creating the copy."),
      );
    });
  }
  return (
    <div className="studio designer">
      {locating && (
        <LocateField
          {...{ p, page, items }}
          whole={locating === "page"}
          close={() => setLocating(undefined)}
          add={(item) => {
            checkpoint();
            setItems([...items, ...item]);
            select(items.length);
            setLocating(undefined);
            setMessage(item.length + " added. Check the placement and labels.");
            requestAnimationFrame(reveal);
          }}
        />
      )}
      <header>
        <div className="bar">
          {brand}
          {editing ? (
            <button onClick={editing.cancel}>
              <ArrowLeft />
              Cancel changes
            </button>
          ) : (
            <button className="project-switch plain" onClick={manage}>
              <FolderOpen />
              <span className="docname">{p.documentName}</span>
            </button>
          )}
          <div className="grow" />
          <button
            disabled={!history.length}
            onClick={() => {
              setItems(history.at(-1)!);
              setHistory(history.slice(0, -1));
              select(-1);
              setMessage("");
            }}
          >
            <Undo2 />
            Undo
          </button>
          <SignOut />
        </div>
      </header>
      <div className="workspace">
        <section className="viewer">
          <div className="toolbar">
            <button
              className="plain"
              aria-label="Previous page"
              disabled={page === 1}
              onClick={() => go(page - 1)}
            >
              <ChevronLeft />
            </button>
            <select
              aria-label="Page"
              value={page}
              onChange={(e) => go(+e.target.value)}
            >
              {p.pages.map((_, i) => (
                <option key={i} value={i + 1}>
                  Page {i + 1} of {p.pages.length}
                </option>
              ))}
            </select>
            <button
              className="plain"
              aria-label="Next page"
              disabled={page === p.pages.length}
              onClick={() => go(page + 1)}
            >
              <ChevronRight />
            </button>
            <div className="grow" />
            <button
              className="plain"
              aria-label="Zoom out"
              disabled={zoom <= 60}
              onClick={() => setZoom(zoom - 20)}
            >
              <Minus />
            </button>
            {zoom}%
            <button
              aria-label="Zoom in"
              className="plain"
              disabled={zoom >= 220}
              onClick={() => setZoom(zoom + 20)}
            >
              <Plus />
            </button>
          </div>
          <div className="canvas">
            <div
              className={"paper placing " + tool}
              ref={paper}
              style={{ width: zoom + "%", maxWidth: zoom * 8 }}
              onPointerDown={(e) => down(e)}
              onPointerMove={move}
              onLostPointerCapture={() => (gesture.current = null)}
              onPointerUp={() => (gesture.current = null)}
            >
              <img
                draggable={false}
                key={page}
                src={"/api/" + url + "/pdf/source?page=" + page}
                onLoad={reveal}
                alt={"Blank page " + page}
              />
              {onPage.flatMap(({ i, v }) =>
                rowsOf(v).map(([x, y, w, h], line) => {
                  return (
                    <button
                      className={
                        "overlay " +
                        (v.type === "check" ? "mark-box " : "") +
                        (v.lines?.length ? "grouped " : "") +
                        (i === index ? "chosen" : "")
                      }
                      key={i + "-" + line}
                      title={v.label}
                      aria-label={
                        "Move " +
                        v.label +
                        (v.lines?.length ? " line " + (line + 1) : "")
                      }
                      onFocus={() => select(i)}
                      onPointerDown={(e) => down(e, i, "move", line)}
                      style={{
                        left: x * 100 + "%",
                        top: y * 100 + "%",
                        width: w * 100 + "%",
                        height: h * 100 + "%",
                      }}
                    >
                      {!line && <span>{i + 1}</span>}
                      {i === index && (
                        <i onPointerDown={(e) => down(e, i, "resize", line)} />
                      )}
                    </button>
                  );
                }),
              )}
            </div>
          </div>
          <div className="legend">
            {onPage.length} on this page ·{" "}
            {selected?.lines?.length
              ? "One answer per group. Drag or resize individual lines."
              : "Drag a field to move it. Resize from its corner."}
          </div>
        </section>
        <section className="panel">
          <h2>{editing ? "Edit placements" : "Place fields"}</h2>
          {editing ? (
            <p>
              Editing <b>{editing.source.documentName}</b>. Save a new copy with
              this interview’s mapping. Existing files and shared links stay
              unchanged.
            </p>
          ) : (
            <p>
              Find fields locally or ask Jev to check the page. Review grouped
              writing lines before creating your copy.
            </p>
          )}
          <div className="row wrap">
            <button className="tinted" onClick={detect}>
              <ScanLine />
              Find fields on page {page}
            </button>
            <button onClick={() => setLocating("page")}>
              <Sparkles />
              Find fields with Jev
            </button>
            <button className="plain" onClick={() => setLocating("one")}>
              <Sparkles />
              Locate with Jev
            </button>
          </div>
          {message && <p role="status">{message}</p>}
          <div className="row wrap drawtools">
            {(["select", "text", "check"] as const).map((k) => (
              <button
                key={k}
                aria-pressed={tool === k}
                className={tool === k ? "primary" : ""}
                onClick={() => setTool(k)}
              >
                {k === "select" ? (
                  <>
                    <MousePointer2 />
                    Select
                  </>
                ) : k === "text" ? (
                  <>
                    <Type />
                    Text
                  </>
                ) : (
                  <>
                    <SquareCheckBig />
                    Checkbox
                  </>
                )}
              </button>
            ))}
          </div>
          {selected && (
            <div className="card">
              <div className="row">
                <b className="grow">
                  Field {index + 1} · Page {page}
                </b>
                <button
                  className="plain"
                  aria-label="Delete field"
                  onClick={() => {
                    checkpoint();
                    setItems(items.filter((_, j) => j !== index));
                    select(-1);
                  }}
                >
                  <Trash2 />
                </button>
              </div>
              <label>
                Field label
                <input
                  maxLength={170}
                  value={selected.label}
                  onFocus={checkpoint}
                  onChange={(e) => change(index, { label: e.target.value })}
                />
              </label>
              <label>
                Field type
                <select
                  aria-label="Field type"
                  disabled={!!selected.lines?.length}
                  value={selected.type}
                  onChange={(e) =>
                    changeType(e.target.value as Placement["type"])
                  }
                >
                  {selected.lines?.length ? (
                    <option value="text">
                      Multiline text · {rowsOf(selected).length} lines
                    </option>
                  ) : (
                    Object.entries(types)
                      .filter(([key]) => key !== "choice")
                      .map(([key, label]) => (
                        <option value={key} key={key}>
                          {label}
                        </option>
                      ))
                  )}
                </select>
              </label>
              {selected.type === "date" && (
                <small>Uses a date picker and prints MM/DD/YYYY.</small>
              )}
              {editing && selected.origin && (
                <small>
                  Custom question wording is kept. Edit it in Map fields.
                </small>
              )}
              {!!selected.lines?.length && (
                <div className="row wrap">
                  <small className="grow">
                    One answer wraps over {rowsOf(selected).length} lines.
                  </small>
                  <button onClick={split}>Split lines</button>
                </div>
              )}
              {!!following.length && (
                <label>
                  Join with a line below
                  <select
                    aria-label="Join with a line below"
                    value=""
                    onChange={(e) => {
                      if (e.target.value) join(+e.target.value);
                    }}
                  >
                    <option value="">Choose a text field…</option>
                    {following.map(({ v, i }) => (
                      <option key={i} value={i}>
                        {i + 1} · {v.label}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </div>
          )}
          <h4>All pages · {items.length} fields</h4>
          {items.map((f, i) => (
            <button
              key={i}
              className={"place-row " + (index === i ? "tinted" : "")}
              onClick={() => {
                go(f.page);
                select(i);
                requestAnimationFrame(reveal);
                paper.current
                  ?.closest(".workspace")
                  ?.querySelector(".panel")
                  ?.scrollTo(0, 0);
              }}
            >
              <small>{i + 1}</small>
              <span className="grow">{f.label || "Add a label"}</span>
              {f.lines?.length ? <small>{rowsOf(f).length} lines</small> : null}
              <small>p{f.page}</small>
            </button>
          ))}
          <p>
            {editing
              ? "The new interview starts as a draft. Answers, tests, approvals and links stay with the previous copy."
              : "Leave signatures for manual signing. Creating a copy saves this layout and opens the new interview."}
          </p>
          {count > 500 && (
            <div role="alert">
              Remove {count - 500} lines or boxes to stay within the 500
              placement limit.
            </div>
          )}
          <div className="actions">
            <button
              className="primary"
              disabled={
                !items.length ||
                count > 500 ||
                items.some((i) => !i.label.trim())
              }
              onClick={() =>
                run("Creating fillable PDF", async () =>
                  open(
                    await api<Project>(url + "/prepare", {
                      revision: p.revision,
                      editing: editing
                        ? {
                            interview: editing.source.id,
                            revision: editing.source.revision,
                          }
                        : undefined,
                      items,
                    }),
                  ),
                )
              }
            >
              {editing ? "Save revised copy" : "Create fillable copy"}{" "}
              <ArrowRight />
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}
