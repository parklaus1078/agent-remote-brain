/** Domain model + pure selectors over the read_api graph (new vocabulary). */

export type NodeKind =
  | 'project' | 'ticket' | 'task' | 'decision' | 'note' | 'document' | 'code' | 'test';
export type Status = 'backlog' | 'in_progress' | 'review' | 'done' | 'blocked';

export interface GNode {
  id: string;
  kind: NodeKind;
  title: string | null;
  status: Status | null;
  ordering: number | null;
  data: Record<string, unknown>;
}

export interface GEdge {
  id: string;
  from: string;
  to: string;
  kind: 'has' | 'subdivides' | 'touches' | 'tested_by' | 'decided' | 'blocks';
}

export interface Graph {
  nodes: GNode[];
  edges: GEdge[];
}

export const STATUSES: Status[] = ['backlog', 'in_progress', 'review', 'done', 'blocked'];

/** A ticket's backlog position: the ordering column, else its `-{n}` id suffix. */
export function ticketOrder(t: GNode): number {
  if (t.ordering != null) return t.ordering;
  const m = /-t?(\d+)$/.exec(t.id);
  return m ? Number(m[1]) : 0;
}

export function orderedTickets(g: Graph): GNode[] {
  return g.nodes.filter((n) => n.kind === 'ticket').sort((a, b) => ticketOrder(a) - ticketOrder(b));
}

/** Children of a node via `has` edges (project→tickets, ticket→tasks). */
export function childrenOf(g: Graph, id: string, kind: NodeKind): GNode[] {
  const childIds = new Set(g.edges.filter((e) => e.kind === 'has' && e.from === id).map((e) => e.to));
  return g.nodes
    .filter((n) => childIds.has(n.id) && n.kind === kind)
    .sort((a, b) => (a.ordering ?? 0) - (b.ordering ?? 0));
}

export function tasksByStatus(g: Graph, status: Status): GNode[] {
  return g.nodes
    .filter((n) => n.kind === 'task' && n.status === status)
    .sort((a, b) => (a.ordering ?? 0) - (b.ordering ?? 0));
}

/** The owning ticket of a task (via `has`). */
export function ticketOf(g: Graph, taskId: string): GNode | undefined {
  const edge = g.edges.find((e) => e.kind === 'has' && e.to === taskId);
  return edge ? g.nodes.find((n) => n.id === edge.from && n.kind === 'ticket') : undefined;
}

/** Deterministic map layout: saved data.pos wins; else project on top,
 *  tickets in a backlog-ordered row, tasks stacked under their ticket.
 *  (Knowledge/code nodes are shown in the task detail, not on the map.) */
export function layout(g: Graph): Record<string, { x: number; y: number }> {
  const pos: Record<string, { x: number; y: number }> = {};
  const saved = (n: GNode) => (n.data?.pos as { x: number; y: number } | undefined) ?? undefined;
  const project = g.nodes.find((n) => n.kind === 'project');
  if (project) pos[project.id] = saved(project) ?? { x: 0, y: 0 };
  orderedTickets(g).forEach((t, i) => {
    pos[t.id] = saved(t) ?? { x: i * 260, y: 140 };
    childrenOf(g, t.id, 'task').forEach((task, j) => {
      pos[task.id] = saved(task) ?? { x: i * 260, y: 260 + j * 90 };
    });
  });
  return pos;
}
