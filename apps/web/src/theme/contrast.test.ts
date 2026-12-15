/// <reference types="node" />
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "vitest";
import css from "../index.css?raw";

type Tokens = Record<string, string>;
const stylesheet = css || readFileSync(resolve(process.cwd(), "src/index.css"), "utf8");

function parseTokens(blockName: string): Tokens {
  const expression = blockName === ":root" ? /:root\s*\{([^}]*)\}/ : /\.dark\s*\{([^}]*)\}/;
  const block = stylesheet.match(expression)?.[1];
  if (!block) throw new Error(`Missing ${blockName} token block`);

  return Object.fromEntries(
    [...block.matchAll(/--([\w-]+):\s*(#[\da-fA-F]{6})\s*;/g)].map(([, name, value]) => [
      name,
      value,
    ]),
  );
}

function luminance(hex: string): number {
  const channels = hex
    .slice(1)
    .match(/.{2}/g)!
    .map((channel) => Number.parseInt(channel, 16) / 255)
    .map((channel) => (channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4));
  return 0.2126 * channels[0]! + 0.7152 * channels[1]! + 0.0722 * channels[2]!;
}

function contrast(foreground: string, background: string): number {
  const ordered = [luminance(foreground), luminance(background)].sort((a, b) => b - a);
  return (ordered[0]! + 0.05) / (ordered[1]! + 0.05);
}

function token(tokens: Tokens, name: string): string {
  const value = tokens[name];
  if (!value) throw new Error(`Missing token --${name}`);
  return value;
}

const requiredVars = [
  "background",
  "foreground",
  "card",
  "card-foreground",
  "popover",
  "popover-foreground",
  "primary",
  "primary-hover",
  "primary-foreground",
  "secondary",
  "secondary-foreground",
  "muted",
  "muted-foreground",
  "accent",
  "accent-foreground",
  "destructive",
  "warning",
  "warning-foreground",
  "danger",
  "danger-foreground",
  "success-soft",
  "success-soft-foreground",
  "border",
  "input",
  "field-border",
  "ring",
  "chart-1",
  "dev",
  "dev-foreground",
];

const textPairs = [
  ["foreground", "background"],
  ["foreground", "card"],
  ["foreground", "popover"],
  ["card-foreground", "card"],
  ["popover-foreground", "popover"],
  ["secondary-foreground", "card"],
  ["secondary-foreground", "secondary"],
  ["muted-foreground", "card"],
  ["muted-foreground", "background"],
  ["muted-foreground", "muted"],
  ["accent-foreground", "accent"],
  ["primary-foreground", "primary"],
  ["primary-foreground", "primary-hover"],
  ["warning-foreground", "warning"],
  ["danger-foreground", "danger"],
  ["success-soft-foreground", "success-soft"],
  ["dev-foreground", "dev"],
  ["destructive", "card"],
] as const;

const nonTextPairs = [
  ["field-border", "card"],
  ["ring", "background"],
  ["chart-1", "card"],
] as const;

test("light and dark theme tokens exist and meet WCAG AA contrast", () => {
  const modes = { light: parseTokens(":root"), dark: parseTokens(".dark") };

  for (const [mode, tokens] of Object.entries(modes)) {
    for (const name of requiredVars) {
      expect(tokens[name], `${mode} token --${name}`).toBeDefined();
    }

    for (const [foreground, background] of textPairs) {
      expect(
        contrast(token(tokens, foreground), token(tokens, background)),
        `${mode}: --${foreground} on --${background}`,
      ).toBeGreaterThanOrEqual(4.5);
    }

    for (const [foreground, background] of nonTextPairs) {
      expect(
        contrast(token(tokens, foreground), token(tokens, background)),
        `${mode}: --${foreground} on --${background}`,
      ).toBeGreaterThanOrEqual(3);
    }
  }
});
