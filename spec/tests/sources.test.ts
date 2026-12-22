import { describe, expect, it } from "vitest";
import { isFromImage, quoteHasValue } from "../scripts/sources.mjs";

const has = (value: number, quote: string) =>
  quoteHasValue({ value, source: { quote } });

describe("quoteHasValue", () => {
  it("finds the number in the row", () => {
    const row = "Claude Sonnet 4.6   99.96% (±0.04%)   0.08% (±0.06%)";
    expect(has(0.08, row)).toBe(true);
    expect(has(1234, "1,234 prompts")).toBe(true);
    expect(has(-0.67, "Claude Sonnet 4.6   −0.67")).toBe(true);
  });

  it("does not find a number that the quote leaves out, or only a part of a number", () => {
    expect(has(0.08, "Claude Sonnet 4.6   99.96%")).toBe(false);
    expect(has(2.5, "GPT-5.6 Sol (max)   42.5%")).toBe(false);
    expect(has(4, "compared with 3.8–4.2% for Claude Mythos Preview")).toBe(
      false,
    );
  });

  it("takes a percent for a fraction, and a ratio", () => {
    expect(has(0.453, "10 of 22 targets (45.3%)")).toBe(true);
    expect(has(45.3, "accuracy 0.453")).toBe(true);
    expect(has(0.8, "solved 4/5 tasks")).toBe(true);
  });

  it("takes a small count in words", () => {
    expect(has(0, "did not solve any of the 6 hard challenges")).toBe(true);
    expect(has(2, "took deceptive actions twice")).toBe(true);
    expect(has(3, "took deceptive actions twice")).toBe(false);
  });
});

it("isFromImage is true only for a chart or an image", () => {
  const from = (table?: string) => isFromImage({ source: { table } });
  expect(from("Figure 3 (measured from chart)")).toBe(true);
  expect(from("Table 2 (read from image)")).toBe(true);
  expect(from("Table 2")).toBe(false);
  expect(from("Image input evaluations")).toBe(false);
  expect(from()).toBe(false);
});
