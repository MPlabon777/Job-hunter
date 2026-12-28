"use client";

import { useState } from "react";
import { Card, Empty, ErrorBox, Loading, PageHead } from "@/components/ui";
import { useApi } from "@/components/useApi";
import { convertPay, money, PERIODS, raise, shiftHours, weekPay, type Period, type Shift } from "@/lib/pay";
import type { Salaries } from "@/lib/types";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export default function SalariesPage() {
  return (
    <>
      <PageHead title="Pay & calculators" sub="What jobs like yours pay, and quick sums for comparing offers." />
      <PayRanges />
      <div className="grid-2">
        <Converter />
        <Raise />
      </div>
      <TimeCard />
    </>
  );
}

function PayRanges() {
  const [form, setForm] = useState({ q: "", location: "" });
  const [query, setQuery] = useState("");
  const pay = useApi<Salaries>(`/salaries${query}`);
  const d = pay.data;
  const search = (e: React.FormEvent) => {
    e.preventDefault();
    const p = new URLSearchParams();
    if (form.q.trim()) p.set("q", form.q.trim());
    if (form.location.trim()) p.set("location", form.location.trim());
    setQuery(p.size ? `?${p}` : "");
  };
  return (
    <Card title="What jobs pay">
      <form className="row gap-s wrap" onSubmit={search}>
        <input className="w-field" placeholder="Job title" aria-label="Job title" value={form.q} onChange={(e) => setForm({ ...form, q: e.target.value })} />
        <input className="w-field" placeholder="Location" aria-label="Pay location" value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} />
        <button className="btn btn-primary">Show pay</button>
      </form>
      <ErrorBox error={pay.error} />
      {!d ? <Loading /> : d.overall ? (
        <>
          <p><strong className="pay-figure">{money(d.overall.median)}</strong> a year is the middle figure. Half of these jobs pay between {money(d.overall.low)} and {money(d.overall.high)}.</p>
          {d.titles.length > 0 && (
            <table className="table">
              <thead><tr><th>Job title</th><th>Middle</th><th>Most pay between</th><th>Jobs</th></tr></thead>
              <tbody>{d.titles.map((t) => (
                <tr key={t.title}><td>{t.title}</td><td><strong>{money(t.median)}</strong></td><td>{money(t.low)} – {money(t.high)}</td><td className="muted">{t.postings}</td></tr>
              ))}</tbody>
            </table>
          )}
        </>
      ) : <Empty title="Not enough jobs with stated pay">Try a shorter title or no location. This gets better as the app finds more jobs.</Empty>}
      {d && <p className="small muted">From {d.postings} full-time postings the app found in the last {d.days} days that state yearly pay in US dollars. Bonuses, stock and benefits are not included.</p>}
    </Card>
  );
}

const num = (s: string) => (s.trim() === "" ? NaN : Number(s));

function Converter() {
  const [amount, setAmount] = useState("40");
  const [per, setPer] = useState<Period>("hour");
  const [hours, setHours] = useState("40");
  const out = convertPay(num(amount), per, num(hours));
  return (
    <Card title="Hourly and yearly pay">
      <div className="form-grid">
        <label>Pay<input type="number" min={0} step="any" value={amount} onChange={(e) => setAmount(e.target.value)} /></label>
        <label>Per<select value={per} onChange={(e) => setPer(e.target.value as Period)}>{PERIODS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select></label>
        <label>Hours a week<input type="number" min={1} max={100} value={hours} onChange={(e) => setHours(e.target.value)} /></label>
      </div>
      <table className="table"><tbody>
        {PERIODS.map(([k, label]) => <tr key={k}><td>{label}</td><td data-period={k}><strong>{money(out[k], k === "hour" || k === "day" ? 2 : 0)}</strong></td></tr>)}
      </tbody></table>
      <p className="small muted">Before tax, for 52 paid weeks and five days a week.</p>
    </Card>
  );
}

function Raise() {
  const [current, setCurrent] = useState("80000");
  const [value, setValue] = useState("5");
  const [by, setBy] = useState<"percent" | "amount" | "new">("percent");
  const r = raise(num(current), num(value), by);
  const ok = Number.isFinite(r.pay) && num(current) > 0;
  return (
    <Card title="Raise or better offer">
      <div className="form-grid">
        <label>Yearly pay now<input type="number" min={0} value={current} onChange={(e) => setCurrent(e.target.value)} /></label>
        <label>Change given as<select value={by} onChange={(e) => setBy(e.target.value as typeof by)}>
          <option value="percent">A percentage</option><option value="amount">An amount a year</option><option value="new">The new yearly pay</option></select></label>
        <label>{by === "percent" ? "Percent" : by === "amount" ? "Extra a year" : "New yearly pay"}<input type="number" step="any" value={value} onChange={(e) => setValue(e.target.value)} /></label>
      </div>
      {ok ? <p><strong className="pay-figure">{money(r.pay)}</strong> a year. That is {money(Math.abs(r.change))} {r.change < 0 ? "less" : "more"} ({r.percent.toFixed(1)}%), or {money(Math.abs(r.change) / 26)} every two weeks before tax.</p>
        : <p className="muted">Fill in both figures.</p>}
    </Card>
  );
}

function TimeCard() {
  const [shifts, setShifts] = useState<Shift[]>(DAYS.map(() => ({ start: "", end: "", breakMinutes: 0 })));
  const [rate, setRate] = useState("25");
  const [limit, setLimit] = useState("40");
  const [multiplier, setMultiplier] = useState("1.5");
  const hours = shifts.reduce((sum, s) => sum + shiftHours(s), 0);
  const total = weekPay(hours, num(rate), num(limit), Number(multiplier));
  const set = (i: number, change: Partial<Shift>) => setShifts(shifts.map((s, n) => (n === i ? { ...s, ...change } : s)));
  return (
    <Card title="Time card and overtime">
      <div className="timecard">
        {DAYS.map((d, i) => (
          <div key={d} className="timecard-row">
            <strong>{d}</strong>
            <input type="time" aria-label={`${d} start`} value={shifts[i].start} onChange={(e) => set(i, { start: e.target.value })} />
            <input type="time" aria-label={`${d} end`} value={shifts[i].end} onChange={(e) => set(i, { end: e.target.value })} />
            <label className="check"><input type="number" className="w-s" min={0} max={600} aria-label={`${d} break in minutes`} value={shifts[i].breakMinutes} onChange={(e) => set(i, { breakMinutes: Number(e.target.value) })} /> min break</label>
            <span className="muted">{shiftHours(shifts[i]).toFixed(2)} h</span>
          </div>
        ))}
      </div>
      <div className="form-grid">
        <label>Hourly pay<input type="number" min={0} step="any" value={rate} onChange={(e) => setRate(e.target.value)} /></label>
        <label>Overtime after (hours a week)<input type="number" min={0} value={limit} onChange={(e) => setLimit(e.target.value)} /></label>
        <label>Overtime pay<select value={multiplier} onChange={(e) => setMultiplier(e.target.value)}><option value="1.5">Time and a half</option><option value="2">Double time</option></select></label>
      </div>
      <p><strong className="pay-figure">{money(total.pay, 2)}</strong> for {hours.toFixed(2)} hours: {total.regular.toFixed(2)} regular and {total.overtime.toFixed(2)} overtime, before tax. Some states also count overtime by the day.</p>
    </Card>
  );
}
