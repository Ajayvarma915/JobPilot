import { type ExpectedPay } from "../types";

const range = (low: number, high: number) => (low === high ? `₹${low} LPA` : `₹${low}–${high} LPA`);

// Pay stated in the posting comes first. Otherwise the company-level guess, marked "Likely".
export function payText(
  compensation?: { min_lpa: number | null; max_lpa: number | null },
  expected?: ExpectedPay | null,
): string {
  if (compensation && compensation.min_lpa !== null) return range(compensation.min_lpa, compensation.max_lpa ?? compensation.min_lpa);
  if (expected) return `Likely ${range(expected.low_lpa, expected.high_lpa)}${expected.confidence === "low" ? " · little data" : ""}`;
  return "Pay not known";
}
