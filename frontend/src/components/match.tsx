import { Badge } from "@/components/ui";
import { humanize } from "@/lib/format";
import type { Match } from "@/lib/types";

const ORDER = ["skills", "experience", "responsibilities", "education", "location", "industry"];

export function MatchExplanation({ match }: { match: Match }) {
  const ex = match.explanation as {
    confirmed_matches?: string[]; not_evidenced_in_profile?: string[];
    missing_information?: string[]; disqualifiers?: string[]; note?: string;
  };
  return (
    <div className="stack">
      {!match.hard_filter_passed && (
        <div className="alert alert-error">
          Filtered out by your rules: {match.rejection_reasons.join("; ")}
        </div>
      )}
      <div className="criteria">
        {ORDER.filter((k) => match.criteria[k]).map((k) => {
          const c = match.criteria[k];
          return (
            <div key={k} className="criterion">
              <div className="row between">
                <strong>{humanize(k)}</strong>
                <span className="muted small">{Math.round(c.score * 100)}% · weight {Math.round(c.weight * 100)}</span>
              </div>
              <span className="bar"><span style={{ width: `${Math.round(c.score * 100)}%` }} /></span>
              {c.evidence.length > 0 && <ul className="small">{c.evidence.map((e, i) => <li key={i}>{e}</li>)}</ul>}
              {c.missing_information.length > 0 && (
                <p className="small muted">Unknown: {c.missing_information.join("; ")}</p>
              )}
            </div>
          );
        })}
      </div>
      {ex.confirmed_matches && ex.confirmed_matches.length > 0 && (
        <div><strong className="small">Confirmed matches</strong>
          <div className="tags">{ex.confirmed_matches.map((s) => <Badge key={s} tone="good">{s}</Badge>)}</div></div>
      )}
      {ex.not_evidenced_in_profile && ex.not_evidenced_in_profile.length > 0 && (
        <div><strong className="small">Not evidenced in your verified profile</strong>
          <div className="tags">{ex.not_evidenced_in_profile.map((s) => <Badge key={s}>{s}</Badge>)}</div>
          {ex.note && <p className="small muted">{ex.note}</p>}</div>
      )}
      <p className="small muted">
        {match.model ? `Reviewed with ${match.model}. ` : "Rule-based score. "}
        Scored {new Date(match.created_at).toLocaleString()}.
      </p>
    </div>
  );
}
