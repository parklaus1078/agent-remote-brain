/** Read-only kanban — one column per task status, ticket chip on each card. */

import type { Graph, Status } from './graph';
import { STATUSES, tasksByStatus, ticketOf } from './graph';

const COLUMN_TITLES: Record<Status, string> = {
  backlog: 'Backlog',
  in_progress: 'In progress',
  review: 'Review',
  done: 'Done',
  blocked: 'Blocked',
};

export function Board({ graph, onSelectTask }: { graph: Graph; onSelectTask: (id: string) => void }) {
  return (
    <div className="board" data-testid="board">
      {STATUSES.map((status) => {
        const tasks = tasksByStatus(graph, status);
        return (
          <section key={status} className={`column column-${status}`}>
            <h2>
              {COLUMN_TITLES[status]} <span className="count">{tasks.length}</span>
            </h2>
            {tasks.map((t) => (
              <button key={t.id} className="card" onClick={() => onSelectTask(t.id)}>
                <span className="ticket-chip">{ticketOf(graph, t.id)?.title ?? ''}</span>
                <span className="card-title">{t.title ?? t.id}</span>
                {status === 'blocked' && (
                  <span className="reason">{String(t.data?.reason ?? '')}</span>
                )}
              </button>
            ))}
          </section>
        );
      })}
    </div>
  );
}
