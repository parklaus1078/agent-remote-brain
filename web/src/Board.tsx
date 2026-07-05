/** Read-only kanban — one column per task status. The status rail on each
 *  column and card is the interface's signature: colour = state, everywhere. */

import type { Graph, Status } from './graph';
import { STATUSES, tasksByStatus, ticketOf } from './graph';

const COLUMN_TITLES: Record<Status, string> = {
  backlog: 'Backlog',
  in_progress: 'In progress',
  review: 'Review',
  done: 'Done',
  blocked: 'Blocked',
};

export function Board({
  graph,
  onSelectTask,
  onSelectTicket,
}: {
  graph: Graph;
  onSelectTask: (id: string) => void;
  onSelectTicket: (id: string) => void;
}) {
  return (
    <div className="board" data-testid="board">
      {STATUSES.map((status) => {
        const tasks = tasksByStatus(graph, status);
        return (
          <section key={status} className={`column rail-${status}`}>
            <h2>
              {COLUMN_TITLES[status]} <span className="count">{tasks.length}</span>
            </h2>
            {tasks.map((t) => {
              const ticket = ticketOf(graph, t.id);
              return (
                <article key={t.id} className={`card rail-${status}`}>
                  {ticket && (
                    <button
                      className="ticket-chip"
                      onClick={() => onSelectTicket(ticket.id)}
                      title={`티켓 열기: ${ticket.title ?? ticket.id}`}
                    >
                      {ticket.title ?? ticket.id}
                    </button>
                  )}
                  <button className="card-title" onClick={() => onSelectTask(t.id)}>
                    {t.title ?? t.id}
                  </button>
                  {status === 'blocked' && (
                    <span className="reason">{String(t.data?.reason ?? '')}</span>
                  )}
                </article>
              );
            })}
          </section>
        );
      })}
    </div>
  );
}
