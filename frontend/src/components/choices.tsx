import type { Tone } from "@/lib/types";

/** A like keeps the job on the liked list and moves similar jobs up in Easy apply. */
export function LikeButton({ liked, name, onClick, small = false }: {
  liked: boolean; name: string; onClick: () => void; small?: boolean;
}) {
  return (
    <button type="button" className={`btn ${small ? "btn-s" : ""} ${liked ? "btn-liked" : ""}`} aria-pressed={liked}
      aria-label={`Like ${name}`} onClick={onClick}>{liked ? "♥ Liked" : "♡ Like"}</button>
  );
}

export function TonePicker({ value, onChange, disabled }: {
  value: Tone; onChange: (tone: Tone) => void; disabled?: boolean;
}) {
  return (
    <select value={value} disabled={disabled} onChange={(e) => onChange(e.target.value as Tone)}>
      <option value="informal">Informal: warm and conversational</option>
      <option value="neutral">Neutral: plain and professional</option>
      <option value="formal">Formal: courteous and traditional</option>
    </select>
  );
}
