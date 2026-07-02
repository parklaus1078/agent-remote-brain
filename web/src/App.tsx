/** Shell — project picker, map/board toggle, live polling, task detail.
 *  Read-only mirror of the brain Postgres: 1.5s conditional-GET polling
 *  (304 when idle), so writes from the MCP tools / brain hooks show up live. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { getGraph, listProjects, type ProjectRow } from './api';
import { Board } from './Board';
import type { Graph } from './graph';
import { Map } from './Map';
import { TaskDetail } from './TaskDetail';

const POLL_MS = 1500;

export function App() {
  const [projects, setProjects] = useState<ProjectRow[]>([]);
  const [pid, setPid] = useState<string | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [view, setView] = useState<'map' | 'board'>('board');
  const [taskId, setTaskId] = useState<string | null>(null);
  const [online, setOnline] = useState(true);
  const etag = useRef<string | null>(null);

  useEffect(() => {
    listProjects()
      .then((rows) => {
        setProjects(rows);
        setPid((cur) => cur ?? rows[0]?.projectId ?? null);
      })
      .catch(() => setOnline(false));
  }, []);

  const poll = useCallback(async () => {
    if (!pid) return;
    try {
      const res = await getGraph(pid, etag.current);
      setOnline(true);
      if (res) {
        etag.current = res.etag;
        setGraph(res.graph);
      }
    } catch {
      setOnline(false); // keep the last graph; flag offline
    }
  }, [pid]);

  useEffect(() => {
    etag.current = null;
    setGraph(null);
    setTaskId(null);
    void poll();
    const timer = setInterval(() => {
      if (!document.hidden) void poll(); // visibility gating
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [poll]);

  return (
    <div className="app">
      <header className="topbar">
        <h1>agent brain</h1>
        <select value={pid ?? ''} onChange={(e) => setPid(e.target.value)} aria-label="project">
          {projects.map((p) => (
            <option key={p.projectId} value={p.projectId}>
              {p.title ?? p.projectId}
            </option>
          ))}
        </select>
        <nav>
          <button className={view === 'board' ? 'active' : ''} onClick={() => setView('board')}>
            Board
          </button>
          <button className={view === 'map' ? 'active' : ''} onClick={() => setView('map')}>
            Map
          </button>
        </nav>
        <span className={online ? 'live' : 'offline'}>{online ? '● live' : '○ offline'}</span>
      </header>
      <main>
        {!graph && <p className="muted">loading…</p>}
        {graph && view === 'board' && <Board graph={graph} onSelectTask={setTaskId} />}
        {graph && view === 'map' && <Map graph={graph} onSelectTask={setTaskId} />}
        {pid && taskId && <TaskDetail pid={pid} taskId={taskId} onClose={() => setTaskId(null)} />}
      </main>
    </div>
  );
}
