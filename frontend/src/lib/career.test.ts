import { describe, expect, it } from "vitest";
import { convertPay, raise, shiftHours, weekPay } from "./pay";
import { addDays, toLocalInput, weekStart } from "./week";

describe("pay", () => {
  it("converts between periods", () => {
    const hourly = convertPay(50, "hour");
    expect(hourly.year).toBe(104000);
    expect(hourly.two_weeks).toBe(4000);
    expect(convertPay(104000, "year").hour).toBe(50);
  });
  it("works out a raise three ways", () => {
    expect(raise(80000, 5, "percent").pay).toBeCloseTo(84000);
    expect(raise(80000, 4000, "amount").percent).toBeCloseTo(5);
    expect(raise(80000, 84000, "new").change).toBe(4000);
  });
  it("counts shifts, breaks and nights", () => {
    expect(shiftHours({ start: "09:00", end: "17:30", breakMinutes: 30 })).toBe(8);
    expect(shiftHours({ start: "22:00", end: "06:00", breakMinutes: 0 })).toBe(8);
    expect(shiftHours({ start: "", end: "17:00", breakMinutes: 0 })).toBe(0);
  });
  it("pays overtime above the limit", () => {
    expect(weekPay(45, 20)).toEqual({ regular: 40, overtime: 5, pay: 950 });
    expect(weekPay(30, 20).pay).toBe(600);
  });
});

describe("week", () => {
  it("starts on Sunday and keeps seven days across a clock change", () => {
    const start = weekStart(new Date(2027, 2, 17, 15));
    expect(start.getDay()).toBe(0);
    expect(addDays(start, 7).getDay()).toBe(0);
    expect(toLocalInput(new Date(2027, 0, 5, 9, 7))).toBe("2027-01-05T09:07");
  });
});
