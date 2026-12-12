import Link from "next/link";
import { humanize, scoreTone, STATUS_TONE } from "@/lib/format";

export function Badge({ tone = "none", children }: { tone?: string; children: React.ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function StatusBadge({ status }: { status: string }) {
  return <Badge tone={STATUS_TONE[status] ?? "none"}>{humanize(status)}</Badge>;
}

export function ScoreBadge({ score, category }: { score: number | null; category?: string | null }) {
  if (category === "rejected") return <Badge tone="low">Filtered out</Badge>;
  if (score === null || score === undefined) return <Badge>Not scored</Badge>;
  return <span className={`score score-${scoreTone(score)}`} title={humanize(category)}>{score}</span>;
}

export function Card({ title, actions, children, className = "" }: {
  title?: React.ReactNode; actions?: React.ReactNode; children: React.ReactNode; className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <header className="card-head">
          {title && <h2>{title}</h2>}
          {actions && <div className="row gap-s">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

export function ErrorBox({ error }: { error: string | null | undefined }) {
  return error ? <div className="alert alert-error" role="alert">{error}</div> : null;
}

export function Notice({ children, tone = "info" }: { children: React.ReactNode; tone?: string }) {
  return <div className={`alert alert-${tone}`}>{children}</div>;
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return <p className="muted" aria-busy="true">{label}</p>;
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children && <div className="muted">{children}</div>}
    </div>
  );
}

export function Stat({ label, value, href }: { label: string; value: React.ReactNode; href?: string }) {
  const inner = (<><div className="stat-value">{value}</div><div className="stat-label">{label}</div></>);
  return href ? <Link className="stat" href={href}>{inner}</Link> : <div className="stat">{inner}</div>;
}

export function PageHead({ title, sub, actions }: { title: string; sub?: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <p className="muted">{sub}</p>}
      </div>
      {actions && <div className="row gap-s">{actions}</div>}
    </div>
  );
}

export function Bar({ value, max, label }: { value: number; max: number; label: string }) {
  const pct = max > 0 ? Math.round((value / max) * 100) : 0;
  return (
    <div className="bar-row">
      <span className="bar-label">{label}</span>
      <span className="bar"><span style={{ width: `${pct}%` }} /></span>
      <span className="bar-value">{value}</span>
    </div>
  );
}
