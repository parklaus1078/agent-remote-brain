/** Ticket detail pane — intent, branch anchor, task roll-up, decisions, files.
 *  Clicking a task drills into its TaskDetail. */

import { useEffect, useState } from 'react';
import { getTicket, type TicketInfo } from './api';

export function TicketDetail({
  pid,
  ticketId,
  onSelectTask,
  onClose,
}: {
  pid: string;
  ticketId: string;
  onSelectTask: (id: string) => void;
  onClose: () => void;
}) {
  const [info, setInfo] = useState<TicketInfo | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let stale = false;
    setInfo(null);
    setError(null);
    getTicket(pid, ticketId)
      .then((t) => !stale && setInfo(t))
      .catch((e: Error) => !stale && setError(e.message));
    return () => {
      stale = true;
    };
  }, [pid, ticketId]);

  return (
    <aside className="detail" data-testid="ticket-detail">
      <header className={`detail-head rail-${info?.status ?? 'none'}`}>
        <div>
          <span className="eyebrow">{ticketId}</span>
          <h2>{info?.title ?? ticketId}</h2>
        </div>
        <button onClick={onClose} aria-label="close">✕</button>
      </header>
      {error && <p className="error">{error}</p>}
      {info && (
        <>
          <dl className="meta">
            <div>
              <dt>status</dt>
              <dd className={`status-text status-${info.status ?? 'none'}`}>{info.status ?? '—'}</dd>
            </div>
            <div>
              <dt>branch</dt>
              <dd className="mono">{info.branch ?? '—'}</dd>
            </div>
          </dl>
          {info.intent && (
            <section>
              <h3>Intent</h3>
              <p className="prose">{info.intent}</p>
            </section>
          )}
          <section>
            <h3>Tasks <span className="count">{info.tasks.length}</span></h3>
            {info.tasks.length === 0 && (
              <p className="empty">아직 태스크가 없다 — 이 브랜치에서 커밋하면 자동으로 생긴다.</p>
            )}
            <ul className="task-list">
              {info.tasks.map((t) => (
                <li key={t.id}>
                  <button className={`task-row rail-${t.status ?? 'none'}`} onClick={() => onSelectTask(t.id)}>
                    <span className="task-title">{t.title ?? t.id}</span>
                    <span className={`status-text status-${t.status ?? 'none'}`}>{t.status}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
          {info.decisions.length > 0 && (
            <section>
              <h3>Decisions</h3>
              <ul className="plain-list">
                {info.decisions.map((d) => (
                  <li key={d.id}>
                    <span className="eyebrow">{d.id}</span> {d.title}
                  </li>
                ))}
              </ul>
            </section>
          )}
          {info.files.length > 0 && (
            <section>
              <h3>Files</h3>
              <ul className="plain-list mono">
                {info.files.map((f) => (
                  <li key={f}>{f}</li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </aside>
  );
}
