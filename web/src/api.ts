/** read_api client — GET only, conditional polling via ETag. */

import type { Graph } from './graph';

// '' = same-origin (vite server/preview proxies /projects·/project to the api);
// set VITE_API_BASE for a direct absolute api url instead.
const BASE: string = import.meta.env.VITE_API_BASE ?? '';

export interface ProjectRow {
  projectId: string;
  title: string | null;
  description: string | null;
  tickets: number;
  tasks: number;
  review: number;
}

export interface TaskDetail {
  node: { id: string; title: string | null; status: string | null; data: Record<string, unknown> } | null;
  diff: { path: string; patch: string }[];
  decision: string | null;
  acceptance: { text: string; met?: boolean }[];
}

export async function listProjects(): Promise<ProjectRow[]> {
  const res = await fetch(`${BASE}/projects`);
  if (!res.ok) throw new Error(`projects: ${res.status}`);
  return res.json();
}

/** Conditional GET: returns null when the server answers 304 (unchanged). */
export async function getGraph(
  pid: string,
  etag: string | null,
): Promise<{ graph: Graph; etag: string | null } | null> {
  const headers: Record<string, string> = etag ? { 'If-None-Match': etag } : {};
  const res = await fetch(`${BASE}/project/${pid}/graph`, { headers });
  if (res.status === 304) return null;
  if (!res.ok) throw new Error(`graph: ${res.status}`);
  return { graph: await res.json(), etag: res.headers.get('etag') };
}

export async function getTask(pid: string, taskId: string): Promise<TaskDetail> {
  const res = await fetch(`${BASE}/project/${pid}/task/${encodeURIComponent(taskId)}`);
  if (!res.ok) throw new Error(`task: ${res.status}`);
  return res.json();
}

export interface TicketInfo {
  id: string;
  title: string | null;
  status: string | null;
  branch: string | null;
  intent: string | null;
  tasks: { id: string; title: string | null; status: string | null }[];
  decisions: { id: string; title: string | null }[];
  files: string[];
}

export async function getTicket(pid: string, ticketId: string): Promise<TicketInfo> {
  const res = await fetch(`${BASE}/project/${pid}/ticket/${encodeURIComponent(ticketId)}`);
  if (!res.ok) throw new Error(`ticket: ${res.status}`);
  return res.json();
}
