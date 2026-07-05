/** Console shell — project picker, board/map, detail pane, theme toggle.
 *  Read-only mirror of the brain Postgres: 1.5s conditional-GET polling
 *  (304 when idle), so writes from the MCP tools / brain hooks show up live. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { getGraph, listProjects, type ProjectRow } from './api';
import { Board } from './Board';
import type { Graph } from './graph';
import { Map } from './Map';
import { TaskDetail } from './TaskDetail';
import { TicketDetail } from './TicketDetail';

const POLL_MS = 1500;

type Selection = { kind: 'ticket' | 'task'; id: string } | null;
type Theme = 'dark' | 'light';

function currentTheme(): Theme {
  return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
}

export function App() {
  const [projects, setProjects] = useState<ProjectRow[]>([]);
  const [pid, setPid] = useState<string | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [view, setView] = useState<'map' | 'board'>('board');
  const [selected, setSelected] = useState<Selection>(null);
  const [online, setOnline] = useState(true);
  const [theme, setTheme] = useState<Theme>(currentTheme);
  const etag = useRef<string | null>(null);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('brain-theme', theme);
  }, [theme]);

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
    setSelected(null);
    void poll();
    const timer = setInterval(() => {
      if (!document.hidden) void poll(); // visibility gating
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [poll]);

  const selectTask = (id: string) => setSelected({ kind: 'task', id });
  const selectTicket = (id: string) => setSelected({ kind: 'ticket', id });

  return (
    <div className="app">
      <header className="topbar">
        <h1>
          agent<span className="accent">brain</span>
        </h1>
        <select value={pid ?? ''} onChange={(e) => setPid(e.target.value)} aria-label="project">
          {projects.map((p) => (
            <option key={p.projectId} value={p.projectId}>
              {p.title ?? p.projectId}
            </option>
          ))}
        </select>
        <nav className="seg" role="tablist">
          <button className={view === 'board' ? 'active' : ''} onClick={() => setView('board')}>
            Board
          </button>
          <button className={view === 'map' ? 'active' : ''} onClick={() => setView('map')}>
            Map
          </button>
        </nav>
        <div className="topbar-right">
          <button
            className="theme-toggle"
            onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
            aria-label={theme === 'dark' ? '라이트 모드로 전환' : '다크 모드로 전환'}
            title={theme === 'dark' ? '라이트 모드로 전환' : '다크 모드로 전환'}
          >
            {theme === 'dark' ? '☀' : '☾'}
          </button>
          <span className={online ? 'live' : 'offline'}>
            <i className="pulse" aria-hidden />
            {online ? 'live' : 'offline'}
          </span>
        </div>
      </header>
      <main>
        {!graph && <p className="empty">불러오는 중…</p>}
        {graph && view === 'board' && (
          <Board graph={graph} onSelectTask={selectTask} onSelectTicket={selectTicket} />
        )}
        {graph && view === 'map' && (
          <Map graph={graph} onSelectTask={selectTask} onSelectTicket={selectTicket} />
        )}
        {pid && selected?.kind === 'task' && (
          <TaskDetail pid={pid} taskId={selected.id} onClose={() => setSelected(null)} />
        )}
        {pid && selected?.kind === 'ticket' && (
          <TicketDetail
            pid={pid}
            ticketId={selected.id}
            onSelectTask={selectTask}
            onClose={() => setSelected(null)}
          />
        )}
      </main>
    </div>
  );
}
