import "@fontsource-variable/inter/wght-italic.css";
import "@fontsource-variable/newsreader/wght-italic.css";
import "@fontsource-variable/source-serif-4/index.css";
import "@fontsource-variable/source-serif-4/wght-italic.css";
import "@fontsource-variable/eb-garamond/index.css";
import "@fontsource-variable/eb-garamond/wght-italic.css";
import "@fontsource-variable/source-sans-3/index.css";
import "@fontsource-variable/source-sans-3/wght-italic.css";
import "@fontsource-variable/jetbrains-mono/index.css";
import "@fontsource-variable/jetbrains-mono/wght-italic.css";
import "@fontsource-variable/roboto/index.css";
import "@fontsource-variable/roboto/wght-italic.css";
import "@fontsource-variable/roboto-serif/index.css";
import "@fontsource-variable/roboto-serif/wght-italic.css";
import "@fontsource-variable/roboto-slab/index.css";
import "@fontsource-variable/roboto-mono/index.css";
import "@fontsource-variable/roboto-mono/wght-italic.css";

export type WordFontOption = {
  name: string;
  cssFamily: string;
  category: "Serif" | "Sans-serif" | "Monospace";
  license: string;
  aliases: string[];
};

export const WORD_FONTS: WordFontOption[] = [
  {
    name: "Source Serif 4",
    cssFamily: '"Source Serif 4 Variable", Georgia, serif',
    category: "Serif",
    license: "SIL OFL 1.1",
    aliases: ["source serif 4", "source serif 4 variable", "source serif pro", "georgia"],
  },
  {
    name: "Roboto Serif",
    cssFamily: '"Roboto Serif Variable", Georgia, serif',
    category: "Serif",
    license: "SIL OFL 1.1",
    aliases: ["roboto serif", "roboto serif variable"],
  },
  {
    name: "Roboto Slab",
    cssFamily: '"Roboto Slab Variable", Georgia, serif',
    category: "Serif",
    license: "Apache 2.0",
    aliases: ["roboto slab", "roboto slab variable"],
  },
  {
    name: "EB Garamond",
    cssFamily: '"EB Garamond Variable", Garamond, Georgia, serif',
    category: "Serif",
    license: "SIL OFL 1.1",
    aliases: ["eb garamond", "eb garamond variable", "garamond"],
  },
  {
    name: "Newsreader",
    cssFamily: '"Newsreader Variable", Georgia, serif',
    category: "Serif",
    license: "SIL OFL 1.1",
    aliases: ["newsreader", "newsreader variable"],
  },
  {
    name: "Roboto",
    cssFamily: '"Roboto Variable", Arial, sans-serif',
    category: "Sans-serif",
    license: "Apache 2.0 / SIL OFL 1.1",
    aliases: ["roboto", "roboto variable"],
  },
  {
    name: "Inter",
    cssFamily: '"Inter Variable", Arial, sans-serif',
    category: "Sans-serif",
    license: "SIL OFL 1.1",
    aliases: ["inter", "inter variable"],
  },
  {
    name: "Source Sans 3",
    cssFamily: '"Source Sans 3 Variable", Arial, sans-serif',
    category: "Sans-serif",
    license: "SIL OFL 1.1",
    aliases: ["source sans 3", "source sans 3 variable", "source sans pro"],
  },
  {
    name: "Roboto Mono",
    cssFamily: '"Roboto Mono Variable", ui-monospace, monospace',
    category: "Monospace",
    license: "Apache 2.0",
    aliases: ["roboto mono", "roboto mono variable"],
  },
  {
    name: "JetBrains Mono",
    cssFamily: '"JetBrains Mono Variable", ui-monospace, monospace',
    category: "Monospace",
    license: "SIL OFL 1.1",
    aliases: ["jetbrains mono", "jetbrains mono variable", "courier new", "consolas"],
  },
];

export const DEFAULT_WORD_FONT = WORD_FONTS[0];
export const WORD_FONT_SIZES = [10, 11, 12, 14, 16, 18, 24] as const;
export const DEFAULT_WORD_FONT_SIZE = 12;

export function resolveWordFont(raw?: string | null): WordFontOption | undefined {
  if (!raw) return undefined;
  const key = raw.trim().toLowerCase();
  return WORD_FONTS.find(
    (f) => f.name.toLowerCase() === key || f.aliases.includes(key),
  );
}

export function cssFontFamily(raw?: string | null): string | undefined {
  const found = resolveWordFont(raw);
  return found?.cssFamily;
}

export function clampFontSize(pt?: number | null): number | undefined {
  if (typeof pt !== "number" || !Number.isFinite(pt)) return undefined;
  const rounded = Math.round(pt);
  if (rounded < 8 || rounded > 48) return undefined;
  return rounded;
}
