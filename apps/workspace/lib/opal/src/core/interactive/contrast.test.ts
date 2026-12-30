import { readFileSync } from "fs";
import { join } from "path";

type Tokens = Record<string, { value: string }>;

const read = (file: string) => readFileSync(join(__dirname, file), "utf8");
const tokens = (file: string) => JSON.parse(read(`../../../../shared/tokens/${file}.json`));
const PRIMITIVES: Tokens = tokens("primitives");
const THEMES: Record<string, Tokens> = {
  light: tokens("semantic-light").light,
  dark: tokens("semantic-dark").dark,
};
const STYLES = read("stateful/styles.css") + read("stateless/styles.css");

/** The hex colour of a token. A reference such as `{blue-60}` is a primitive or another token of the theme. */
function hex(theme: string, name: string): string {
  const value = (THEMES[theme]?.[name] ?? PRIMITIVES[name])?.value;
  if (!value) throw new Error(`No token ${name}`);
  return value.startsWith("{") ? hex(theme, value.slice(1, -1)) : value;
}

function luminance(color: string): number {
  if (!/^#[0-9a-f]{6}$/i.test(color)) throw new Error(`Not an opaque colour: ${color}`);
  const [r, g, b] = [1, 3, 5].map((at) => {
    const part = parseInt(color.slice(at, at + 2), 16) / 255;
    return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(one: string, other: string): number {
  const [low, high] = [luminance(one), luminance(other)].sort((a, b) => a - b) as [number, number];
  return (high + 0.05) / (low + 0.05);
}

/** The text colour that a variant gives a state or a prominence at rest. */
function textToken(variant: string, kind: "state" | "prominence", name: string): string {
  const rule = STYLES.split(`[data-interactive-variant="${variant}"][data-interactive-${kind}="${name}"] {`)[1];
  const token = rule?.split("}")[0]?.match(/--interactive-foreground: var\(--([\w-]+)\)/)?.[1];
  if (!token) throw new Error(`No text colour for ${variant} ${name}`);
  return token;
}

// At rest, on a page or in a menu, hovered and pressed.
const BACKGROUNDS = ["action-selection-01", "background-tint-01", "background-neutral-00", "background-tint-02", "background-tint-00"];

function expectReadable(theme: string, token: string) {
  for (const background of BACKGROUNDS) {
    const enough = contrast(hex(theme, token), hex(theme, background)) >= 4.5;
    expect({ background, enough }).toEqual({ background, enough: true });
  }
}

describe.each(["light", "dark"])("coloured text in %s mode can be read on its backgrounds", (theme) => {
  it.each([
    ["select-heavy", "selected"],
    ["select-heavy", "filled"],
    ["select-card", "selected"],
    ["select-light", "selected"],
    ["select-light", "filled"],
  ])("options: %s, %s", (variant, state) => expectReadable(theme, textToken(variant, "state", state)));

  it.each(["secondary", "tertiary", "internal"])("action buttons: %s", (prominence) =>
    expectReadable(theme, textToken("action", "prominence", prominence))
  );

  it("links", () => expectReadable(theme, "action-text-link-05"));

  it.each(["status-error-00", "background-tint-00", "background-tint-01", "background-neutral-00"])("error text on %s", (background) =>
    expect(contrast(hex(theme, "status-text-error-05"), hex(theme, background))).toBeGreaterThanOrEqual(4.5)
  );
});
