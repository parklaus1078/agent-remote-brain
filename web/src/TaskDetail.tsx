/** Task detail pane — intent, status, decision, acceptance, per-file diffs.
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

  const node = detail?.node;
  const intent = node?.data?.intent as string | undefined;

  return (
    <aside className="detail" data-testid="task-detail">
      <header className={`detail-head rail-${node?.status ?? 'none'}`}>
        <div>
          <span className="eyebrow">{taskId}</span>
          <h2>{node?.title ?? taskId}</h2>
        </div>
        <button onClick={onClose} aria-label="close">✕</button>
      </header>
      {error && <p className="error">{error}</p>}
      {node && (
        <>
          <dl className="meta">
            <div>
              <dt>status</dt>
              <dd className={`status-text status-${node.status ?? 'none'}`}>{node.status ?? '—'}</dd>
            </div>
            {typeof node.data?.commit === 'string' && (
              <div>
                <dt>commit</dt>
                <dd className="mono">{(node.data.commit as string).slice(0, 8)}</dd>
              </div>
            )}
          </dl>
          {intent && (
            <section>
              <h3>Intent</h3>
              <p className="prose">{intent}</p>
            </section>
          )}
          {detail.decision && (
            <section>
              <h3>Decision</h3>
              <p className="prose">{detail.decision}</p>
            </section>
          )}
          {detail.acceptance.length > 0 && (
            <section>
              <h3>Acceptance</h3>
              <ul className="plain-list">
                {detail.acceptance.map((a, i) => (
                  <li key={i} className={a.met ? 'met' : ''}>
                    {a.met ? '●' : '○'} {a.text}
                  </li>
                ))}
              </ul>
            </section>
          )}
          <section>
            <h3>Diff</h3>
            {detail.diff.length === 0 && (
              <p className="empty">아직 커밋이 없다 — 커밋되면 파일별 diff와 코드 링크가 여기 채워진다.</p>
            )}
            {detail.diff.map((f) => (
              <details key={f.path} open={detail.diff.length === 1}>
                <summary className="mono">{f.path}</summary>
                <pre>{f.patch || '(path only)'}</pre>
              </details>
            ))}
          </section>
        </>
      )}
    </aside>
  );
}
