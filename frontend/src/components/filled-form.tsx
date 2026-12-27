"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/ui";
import { api } from "@/lib/api";
import type { ApplicationAnswer } from "@/lib/types";

const SOURCE: Record<string, string> = {
  profile: "Your profile", document: "Approved document", saved_answer: "Your saved answer",
  approved_cover_letter: "Approved cover letter", general_answer: "General answer",
};

/** Every answer on the filled form and where it came from. */
export function AnswerTable({ answers }: { answers: ApplicationAnswer[] }) {
  return (
    <table className="table">
      <thead><tr><th>Question</th><th>Answer</th><th>From</th></tr></thead>
      <tbody>
        {answers.map((x) => (
          <tr key={x.id}>
            <td>{x.field_label}</td>
            <td>{x.field_type === "file" ? <Badge tone="info">{x.answer?.split(":")[0].replace("_", " ")}</Badge> : <span className="prewrap">{(x.answer ?? "").slice(0, 300)}</span>}
              {x.sensitive && <>{" "}<Badge tone="ok">sensitive</Badge></>}</td>
            <td className="muted small">{SOURCE[x.source] ?? x.source}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function PreviewImage({ appId, version }: { appId: string; version: string }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let revoke: string | null = null;
    api<Blob>(`/applications/${appId}/preview.png`, { raw: true })
      .then((b) => { revoke = URL.createObjectURL(b); setUrl(revoke); })
      .catch(() => setUrl(null));
    return () => { if (revoke) URL.revokeObjectURL(revoke); };
  }, [appId, version]);
  return url ? <details><summary className="small">Screenshot of the filled form</summary>
    <img src={url} alt="Filled application form" className="shot" /></details> : null;
}
