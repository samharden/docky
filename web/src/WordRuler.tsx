import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import type { WordPageMargins } from "./word";

export const PAGE_WIDTH_IN = 8.5;
const STEP_IN = 0.125;
const MIN_MARGIN_IN = 0.5;
const MAX_MARGIN_IN = 2.5;
const MIN_CONTENT_IN = 1.5;

const snap = (v: number) => Math.round(v / STEP_IN) * STEP_IN;
const clamp = (v: number, lo: number, hi: number) =>
  Math.max(lo, Math.min(hi, v));
const pct = (inches: number) => `${(inches / PAGE_WIDTH_IN) * 100}%`;

type HandleKind =
  | "margin-left"
  | "margin-right"
  | "first-line"
  | "indent-left"
  | "indent-right";

type Props = {
  zoom: number;
  margins: WordPageMargins;
  indentLeft: number;
  indentRight: number;
  firstLineIndent: number;
  inList: boolean;
  disabled?: boolean;
  onChangeMargins: (next: WordPageMargins) => void;
  onChangeIndents: (patch: {
    indentLeft?: number;
    indentRight?: number;
    firstLineIndent?: number;
  }) => void;
  onGuideChange?: (guideInches: number | null) => void;
};

export function WordRuler({
  zoom,
  margins,
  indentLeft,
  indentRight,
  firstLineIndent,
  inList,
  disabled,
  onChangeMargins,
  onChangeIndents,
  onGuideChange,
}: Props) {
  const trackRef = useRef<HTMLDivElement>(null);
  const [dragging, setDragging] = useState<{
    kind: HandleKind;
    inches: number;
    label: string;
  } | null>(null);

  const printable = Math.max(
    MIN_CONTENT_IN,
    PAGE_WIDTH_IN - margins.left - margins.right,
  );
  const leftIndentPos = margins.left + indentLeft;
  const firstLinePos = clamp(
    margins.left + indentLeft + firstLineIndent,
    margins.left,
    PAGE_WIDTH_IN - margins.right - 0.5,
  );
  const rightIndentPos = PAGE_WIDTH_IN - margins.right - indentRight;

  function applyValue(kind: HandleKind, rawPosIn: number) {
    const pos = snap(clamp(rawPosIn, 0, PAGE_WIDTH_IN));
    if (kind === "margin-left") {
      const nextLeft = clamp(
        pos,
        MIN_MARGIN_IN,
        Math.min(MAX_MARGIN_IN, PAGE_WIDTH_IN - margins.right - MIN_CONTENT_IN),
      );
      onChangeMargins({ ...margins, left: nextLeft });
      setDragging({
        kind,
        inches: nextLeft,
        label: `Left margin ${nextLeft.toFixed(2).replace(/\.?0+$/, "")}"`,
      });
      onGuideChange?.(nextLeft);
      return;
    }
    if (kind === "margin-right") {
      const nextRight = clamp(
        snap(PAGE_WIDTH_IN - pos),
        MIN_MARGIN_IN,
        Math.min(MAX_MARGIN_IN, PAGE_WIDTH_IN - margins.left - MIN_CONTENT_IN),
      );
      onChangeMargins({ ...margins, right: nextRight });
      const guide = PAGE_WIDTH_IN - nextRight;
      setDragging({
        kind,
        inches: guide,
        label: `Right margin ${nextRight.toFixed(2).replace(/\.?0+$/, "")}"`,
      });
      onGuideChange?.(guide);
      return;
    }
    if (kind === "first-line") {
      const maxFirst = Math.max(0, printable - indentLeft - indentRight - 0.5);
      const nextFirst = clamp(
        snap(pos - margins.left - indentLeft),
        -indentLeft,
        Math.min(3, maxFirst),
      );
      onChangeIndents({ firstLineIndent: nextFirst });
      const guide = margins.left + indentLeft + nextFirst;
      setDragging({
        kind,
        inches: guide,
        label: `First line ${(indentLeft + nextFirst).toFixed(2).replace(/\.?0+$/, "")}"`,
      });
      onGuideChange?.(guide);
      return;
    }
    if (kind === "indent-left") {
      const maxLeft = Math.max(0, printable - indentRight - MIN_CONTENT_IN);
      const nextLeft = clamp(snap(pos - margins.left), 0, maxLeft);
      onChangeIndents({ indentLeft: nextLeft });
      const guide = margins.left + nextLeft;
      setDragging({
        kind,
        inches: guide,
        label: `Left indent ${nextLeft.toFixed(2).replace(/\.?0+$/, "")}"`,
      });
      onGuideChange?.(guide);
      return;
    }
    if (kind === "indent-right") {
      const maxRight = Math.max(0, printable - indentLeft - MIN_CONTENT_IN);
      const nextRight = clamp(
        snap(PAGE_WIDTH_IN - margins.right - pos),
        0,
        maxRight,
      );
      onChangeIndents({ indentRight: nextRight });
      const guide = PAGE_WIDTH_IN - margins.right - nextRight;
      setDragging({
        kind,
        inches: guide,
        label: `Right indent ${nextRight.toFixed(2).replace(/\.?0+$/, "")}"`,
      });
      onGuideChange?.(guide);
    }
  }

  function pointerToInches(e: PointerEvent): number {
    const rect = trackRef.current!.getBoundingClientRect();
    if (!rect.width) return 0;
    return ((e.clientX - rect.left) / rect.width) * PAGE_WIDTH_IN;
  }

  function startDrag(kind: HandleKind) {
    return (e: PointerEvent<HTMLButtonElement>) => {
      if (disabled || e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      e.currentTarget.setPointerCapture(e.pointerId);
      applyValue(kind, pointerToInches(e));
    };
  }

  function onMove(kind: HandleKind) {
    return (e: PointerEvent<HTMLButtonElement>) => {
      if (!dragging || dragging.kind !== kind) return;
      applyValue(kind, pointerToInches(e));
    };
  }

  function endDrag() {
    if (!dragging) return;
    setDragging(null);
    onGuideChange?.(null);
  }

  function onKey(kind: HandleKind) {
    return (e: KeyboardEvent<HTMLButtonElement>) => {
      if (disabled) return;
      const delta =
        e.key === "ArrowRight" ? STEP_IN : e.key === "ArrowLeft" ? -STEP_IN : 0;
      if (!delta) return;
      e.preventDefault();
      if (kind === "margin-left") applyValue(kind, margins.left + delta);
      else if (kind === "margin-right")
        applyValue(kind, PAGE_WIDTH_IN - margins.right + delta);
      else if (kind === "first-line") applyValue(kind, firstLinePos + delta);
      else if (kind === "indent-left") applyValue(kind, leftIndentPos + delta);
      else if (kind === "indent-right")
        applyValue(kind, rightIndentPos + delta);
      setDragging(null);
      onGuideChange?.(null);
    };
  }

  // Build 1/8-inch ticks from 0 to 8.5"
  const ticks: number[] = [];
  for (let i = 1; i < PAGE_WIDTH_IN * 8; i++) {
    ticks.push(i / 8);
  }

  return (
    <div
      className="word-ruler-wrap"
      style={{ width: zoom + "%", maxWidth: zoom * 8 }}
    >
      <div
        ref={trackRef}
        className="word-ruler"
        role="group"
        aria-label="Page ruler"
      >
        <div
          className="word-ruler-margin left"
          style={{ width: pct(margins.left) }}
        />
        <div
          className="word-ruler-margin right"
          style={{ width: pct(margins.right) }}
        />

        {ticks.map((inch) => {
          const whole = Math.abs(inch - Math.round(inch)) < 0.001;
          const half = Math.abs(inch * 2 - Math.round(inch * 2)) < 0.001;
          const quarter = Math.abs(inch * 4 - Math.round(inch * 4)) < 0.001;
          const relFromMargin = inch - margins.left;
          const num =
            whole && inch > margins.left + 0.05 && inch < PAGE_WIDTH_IN - margins.right - 0.05
              ? Math.round(relFromMargin)
              : null;
          return (
            <span
              key={inch}
              aria-hidden="true"
              className={
                "word-ruler-tick " +
                (whole ? "whole" : half ? "half" : quarter ? "quarter" : "eighth")
              }
              style={{ left: pct(inch) }}
            >
              {num !== null && num > 0 && <b>{num}</b>}
            </span>
          );
        })}

        {/* Left page margin slider */}
        <button
          type="button"
          className="word-ruler-handle margin-handle"
          style={{ left: pct(margins.left) }}
          role="slider"
          aria-label="Left page margin"
          aria-valuemin={MIN_MARGIN_IN}
          aria-valuemax={MAX_MARGIN_IN}
          aria-valuenow={Number(margins.left.toFixed(3))}
          aria-valuetext={`${margins.left.toFixed(2)} inches`}
          title={`Left page margin (${margins.left.toFixed(2)}")`}
          disabled={disabled}
          onPointerDown={startDrag("margin-left")}
          onPointerMove={onMove("margin-left")}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
          onKeyDown={onKey("margin-left")}
        />

        {/* Right page margin slider */}
        <button
          type="button"
          className="word-ruler-handle margin-handle"
          style={{ left: pct(PAGE_WIDTH_IN - margins.right) }}
          role="slider"
          aria-label="Right page margin"
          aria-valuemin={MIN_MARGIN_IN}
          aria-valuemax={MAX_MARGIN_IN}
          aria-valuenow={Number(margins.right.toFixed(3))}
          aria-valuetext={`${margins.right.toFixed(2)} inches`}
          title={`Right page margin (${margins.right.toFixed(2)}")`}
          disabled={disabled}
          onPointerDown={startDrag("margin-right")}
          onPointerMove={onMove("margin-right")}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
          onKeyDown={onKey("margin-right")}
        />

        {!inList && (
          <>
            {/* First-line indent bar */}
            <button
              type="button"
              className="word-ruler-handle first-line-handle"
              style={{ left: pct(firstLinePos) }}
              role="slider"
              aria-label="First-line indent"
              aria-valuemin={-3}
              aria-valuemax={3}
              aria-valuenow={Number(firstLineIndent.toFixed(3))}
              aria-valuetext={`${firstLineIndent.toFixed(2)} inches`}
              title={`First-line indent (${firstLineIndent.toFixed(2)}")`}
              disabled={disabled}
              onPointerDown={startDrag("first-line")}
              onPointerMove={onMove("first-line")}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              onKeyDown={onKey("first-line")}
            />

            {/* Left paragraph indent triangle */}
            <button
              type="button"
              className="word-ruler-handle left-indent-handle"
              style={{ left: pct(leftIndentPos) }}
              role="slider"
              aria-label="Left indent"
              aria-valuemin={0}
              aria-valuemax={4}
              aria-valuenow={Number(indentLeft.toFixed(3))}
              aria-valuetext={`${indentLeft.toFixed(2)} inches`}
              title={`Left indent (${indentLeft.toFixed(2)}")`}
              disabled={disabled}
              onPointerDown={startDrag("indent-left")}
              onPointerMove={onMove("indent-left")}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              onKeyDown={onKey("indent-left")}
            />

            {/* Right paragraph indent triangle */}
            <button
              type="button"
              className="word-ruler-handle right-indent-handle"
              style={{ left: pct(rightIndentPos) }}
              role="slider"
              aria-label="Right indent"
              aria-valuemin={0}
              aria-valuemax={4}
              aria-valuenow={Number(indentRight.toFixed(3))}
              aria-valuetext={`${indentRight.toFixed(2)} inches`}
              title={`Right indent (${indentRight.toFixed(2)}")`}
              disabled={disabled}
              onPointerDown={startDrag("indent-right")}
              onPointerMove={onMove("indent-right")}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              onKeyDown={onKey("indent-right")}
            />
          </>
        )}

        {dragging && (
          <span
            className="word-ruler-pill"
            style={{ left: pct(dragging.inches) }}
          >
            {dragging.label}
          </span>
        )}
      </div>
    </div>
  );
}
