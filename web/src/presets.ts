import { useEffect, useState } from "react";
import { api, type Field, type Question } from "./types";

export type PresetMeta = {
  id: string;
  label: string;
  group: string;
  state?: string;
  count: number;
};

export type PresetCatalog = {
  presets: PresetMeta[];
  options: Record<string, string[]>;
};

let cached: PresetCatalog | undefined;
let inflight: Promise<PresetCatalog> | undefined;

export function loadPresets(): Promise<PresetCatalog> {
  if (cached) return Promise.resolve(cached);
  if (!inflight) {
    inflight = api<PresetCatalog>("presets")
      .then((data) => {
        cached = data;
        return data;
      })
      .catch((err) => {
        inflight = undefined;
        throw err;
      });
  }
  return inflight;
}

export function usePresets() {
  const [catalog, setCatalog] = useState<PresetCatalog | undefined>(cached);
  useEffect(() => {
    if (cached) return;
    let active = true;
    loadPresets()
      .then((data) => {
        if (active) setCatalog(data);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);
  return catalog;
}

export function questionOptions(
  q: Question | undefined,
  linkedFields: Field[],
  catalog?: PresetCatalog,
): string[] {
  if (!q) return [];
  if (q.type === "choice" && linkedFields[0]?.options) {
    return Object.keys(linkedFields[0].options);
  }
  if (q.preset) {
    return catalog?.options[q.preset] ?? [];
  }
  if (q.options?.length) {
    return q.options;
  }
  return [];
}

export function presetLabel(id: string, catalog?: PresetCatalog): string {
  if (!id) return "";
  const match = catalog?.presets.find((item) => item.id === id);
  if (match) return match.label;
  if (id.startsWith("counties:")) return id.slice(9) + " counties";
  if (id === "us_states") return "US states";
  if (id === "us_state_abbr") return "US state codes";
  if (id === "fl_circuits") return "Florida judicial circuits";
  return id;
}

export function parseCustomOptions(raw: string): string[] {
  return raw
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

export function validateCustomOptions(items: string[]): string {
  if (items.length < 2) return "Enter at least two options (one per line).";
  if (items.length > 400) return "Use at most 400 options.";
  const seen = new Set<string>();
  for (const item of items) {
    if (item.length > 200) return "Keep each option within 200 characters.";
    const key = item.toLowerCase();
    if (seen.has(key)) return `Duplicate option: "${item}".`;
    seen.add(key);
  }
  return "";
}
