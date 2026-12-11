import { expect, it } from "vitest";
import {
  duration,
  formatBytes,
  formatDate,
  formatNumber,
  formatTime,
} from "../src/format";

it("formats size and numbers for the Russian locale", () => {
  expect(formatBytes(null)).toBe("—");
  expect(formatBytes(0)).toBe("0 Б");
  expect(formatBytes(1536)).toBe("1,5 КБ");
  expect(formatNumber(1000).replace(/\s/g, " ")).toBe("1 000");
});

it("formats missing dates and rounds durations down to whole seconds", () => {
  expect(formatDate(null)).toBe("—");
  expect(formatTime(null)).toBe("—");
  expect(duration(null)).toBe("—");
  expect(duration(3661.9)).toBe("01:01:01");
});
