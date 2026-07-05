/** Read-only ticket map — the graph rendered as React Flow nodes/edges.
 *  Node border carries the same status-rail colour language as the board. */

import { Background, ReactFlow, type Edge, type Node } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import type { GNode, Graph } from './graph';
import { layout } from './graph';

const MAP_KINDS = new Set(['project', 'ticket', 'task']);

function label(n: GNode): string {
  const status = n.status ? ` · ${n.status}` : '';
  return `${n.title ?? n.id}${status}`;
}

export function Map({
  graph,
  onSelectTask,
  onSelectTicket,
}: {
  graph: Graph;
  onSelectTask: (id: string) => void;
  onSelectTicket: (id: string) => void;
}) {
  const pos = layout(graph);
  const nodes: Node[] = graph.nodes
    .filter((n) => MAP_KINDS.has(n.kind))
    .map((n) => ({
      id: n.id,
      position: pos[n.id] ?? { x: 0, y: 0 },
      data: { label: label(n) },
      className: `node-${n.kind} rail-${n.status ?? 'none'}`,
    }));
  const shown = new Set(nodes.map((n) => n.id));
  const edges: Edge[] = graph.edges
    .filter((e) => shown.has(e.from) && shown.has(e.to))
    .map((e) => ({
      id: e.id,
      source: e.from,
      target: e.to,
      animated: e.kind === 'blocks',
      label: e.kind === 'has' ? undefined : e.kind,
    }));
  return (
    <div className="map" data-testid="map">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        fitView
        nodesDraggable={false}
        nodesConnectable={false}
        edgesFocusable={false}
        proOptions={{ hideAttribution: true }}
        onNodeClick={(_, node) => {
          const gn = graph.nodes.find((n) => n.id === node.id);
          if (gn?.kind === 'task') onSelectTask(gn.id);
          if (gn?.kind === 'ticket') onSelectTicket(gn.id);
        }}
      >
        <Background gap={24} size={1} />
      </ReactFlow>
    </div>
  );
}
