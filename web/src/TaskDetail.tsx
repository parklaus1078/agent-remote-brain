/** Task detail side panel — status, decision, acceptance, per-file diffs.
 *  Diff text renders as React text nodes (auto-escaped — no XSS surface). */

import { useEffect, useState } from 'react';
import { getTask, type TaskDetail as Detail } from './api';

export function TaskDetail({
  pid,
  taskId,
  onClose,
}: {
  pid: string;
  taskId: string;
  onClose: () => void;
}) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let stale = false;
    setDetail(null);
    setError(null);
    getTask(pid, taskId)
      .then((d) => !stale && setDetail(d))
      .catch((e: Error) => !stale && setError(e.message));
    return () => {
      stale = true;
    };
  }, [pid, taskId]);

  return (
    <aside className="detail" data-testid="task-detail">
      <header>
        <h2>{detail?.node?.title ?? taskId}</h2>
        <button onClick={onClose} aria-label="close">
          ✕
        </button>
      </header>
      {error && <p className="error">{error}</p>}
      {detail?.node && (
        <>
          <p className="status">status: {detail.node.status}</p>
          {detail.decision && (
            <section>
              <h3>Decision</h3>
              <p>{detail.decision}</p>
            </section>
          )}
          {detail.acceptance.length > 0 && (
            <section>
              <h3>Acceptance</h3>
              <ul>
                {detail.acceptance.map((a, i) => (
                  <li key={i}>
                    {a.met ? '✓' : '○'} {a.text}
                  </li>
                ))}
              </ul>
            </section>
          )}
          <section>
            <h3>Diff</h3>
            {detail.diff.length === 0 && <p className="muted">no captured diff</p>}
            {detail.diff.map((f) => (
              <details key={f.path} open={detail.diff.length === 1}>
                <summary>{f.path}</summary>
                <pre>{f.patch || '(path only)'}</pre>
              </details>
            ))}
          </section>
        </>
      )}
    </aside>
  );
}
