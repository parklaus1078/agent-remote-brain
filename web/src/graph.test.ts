import { describe, expect, test } from 'vitest';
import type { Graph } from './graph';
import { childrenOf, layout, orderedTickets, tasksByStatus, ticketOf, ticketOrder } from './graph';

const g: Graph = {
  nodes: [
    { id: 'p', kind: 'project', title: 'P', status: null, ordering: null, data: {} },
    { id: 'p-1', kind: 'ticket', title: 'T1', status: 'backlog', ordering: 2, data: {} },
    { id: 'p-2', kind: 'ticket', title: 'T2', status: 'backlog', ordering: 1, data: {} },
    { id: 'p-1-s1', kind: 'task', title: 'work', status: 'in_progress', ordering: 1, data: {} },
    { id: 'cr:x.py', kind: 'code', title: 'x.py', status: null, ordering: null, data: {} },
  ],
  edges: [
    { id: 'e1', from: 'p', to: 'p-1', kind: 'has' },
    { id: 'e2', from: 'p', to: 'p-2', kind: 'has' },
    { id: 'e3', from: 'p-1', to: 'p-1-s1', kind: 'has' },
    { id: 'e4', from: 'p-1-s1', to: 'cr:x.py', kind: 'touches' },
  ],
};

describe('selectors', () => {
  test('orderedTickets sorts by the ordering column', () => {
    expect(orderedTickets(g).map((t) => t.id)).toEqual(['p-2', 'p-1']);
  });

  test('ticketOrder falls back to the id suffix', () => {
    const legacy = { ...g.nodes[1], ordering: null, id: 'p-t7' };
    expect(ticketOrder(legacy)).toBe(7);
  });

  test('childrenOf follows has edges with a kind filter', () => {
    expect(childrenOf(g, 'p-1', 'task').map((n) => n.id)).toEqual(['p-1-s1']);
    expect(childrenOf(g, 'p-1', 'code')).toEqual([]); // touches is not has
  });

  test('tasksByStatus and ticketOf', () => {
    expect(tasksByStatus(g, 'in_progress')[0].id).toBe('p-1-s1');
    expect(ticketOf(g, 'p-1-s1')?.id).toBe('p-1');
  });

  test('layout: saved pos wins, tasks stack under their ticket', () => {
    const pos = layout(g);
    expect(pos['p']).toEqual({ x: 0, y: 0 });
    expect(pos['p-1-s1'].y).toBeGreaterThan(pos['p-1'].y);
    expect(pos['cr:x.py']).toBeUndefined(); // code stays off the map
  });
});
