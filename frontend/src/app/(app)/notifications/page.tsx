"use client";

import Link from "next/link";
import { Empty, ErrorBox, Loading, PageHead } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import type { Notification } from "@/lib/types";

export default function NotificationsPage() {
  const notes = useApi<Notification[]>("/notifications");
  const action = useAction();
  const unread = notes.data?.filter((n) => !n.read_at).length ?? 0;
  const markRead = async (n: Notification) => {
    if (n.read_at) return;
    const r = await action.run(() => api<Notification>(`/notifications/${n.id}/read`, { method: "POST" }));
    if (r) {
      notes.setData((notes.data ?? []).map((x) => (x.id === r.id ? r : x)));
      window.dispatchEvent(new Event("automation-changed"));
    }
  };
  return (
    <>
      <PageHead title="Notifications" sub={`${unread} unread`} actions={unread > 0 &&
        <button className="btn btn-s" onClick={() => void action.run(async () => { await api("/notifications/read-all", { method: "POST" }); await notes.reload(); })}>Mark all read</button>} />
      <ErrorBox error={action.error ?? notes.error} />
      {notes.loading && !notes.data ? <Loading /> : !notes.data?.length ? <Empty title="No notifications" /> : (
        <ul className="notes">
          {notes.data.map((n) => (
            <li key={n.id} className={n.read_at ? "" : "unread"}>
              <div className="grow">
                <strong>{n.link ? <Link href={n.link} onClick={() => void markRead(n)}>{n.title}</Link> : n.title}</strong>
                {n.body && <div className="muted small">{n.body}</div>}
              </div>
              <span className="muted small">{timeAgo(n.created_at)}</span>
              {!n.read_at && <button className="btn btn-s btn-ghost" onClick={() => void markRead(n)}>Mark read</button>}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
