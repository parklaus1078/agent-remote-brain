import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { App } from './App';

const GRAPH = {
  nodes: [
    { id: 'p', kind: 'project', title: 'Demo', status: null, ordering: null, data: {} },
    { id: 'p-1', kind: 'ticket', title: 'Feature', status: 'backlog', ordering: 1, data: {} },
    { id: 'p-1-s1', kind: 'task', title: 'implement it', status: 'in_progress', ordering: 1, data: {} },
  ],
  edges: [
    { id: 'e1', from: 'p', to: 'p-1', kind: 'has' },
    { id: 'e2', from: 'p-1', to: 'p-1-s1', kind: 'has' },
  ],
};

const TASK = {
  node: {
    id: 'p-1-s1', title: 'implement it', status: 'in_progress',
    data: { intent: 'make the schema first' },
  },
  diff: [{ path: 'src/x.py', patch: '@@ -0,0 +1 @@\n+x = 1' }],
  decision: 'we decided X',
  acceptance: [],
};

const TICKET = {
  id: 'p-1', title: 'Feature', status: 'backlog', branch: 'feature/x',
  intent: 'build the card input feature',
  tasks: [{ id: 'p-1-s1', title: 'implement it', status: 'in_progress' }],
  decisions: [], files: ['src/x.py'],
};

beforeEach(() => {
  document.documentElement.dataset.theme = 'dark';
  localStorage.clear();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: RequestInfo | URL) => {
      const path = String(url);
      if (path.endsWith('/projects')) {
        return new Response(
          JSON.stringify([{ projectId: 'p', title: 'Demo', description: null, tickets: 1, tasks: 1, review: 0 }]),
        );
      }
      if (path.includes('/graph')) {
        return new Response(JSON.stringify(GRAPH), { headers: { ETag: 'W/"1"' } });
      }
      if (path.includes('/ticket/')) return new Response(JSON.stringify(TICKET));
      if (path.includes('/task/')) return new Response(JSON.stringify(TASK));
      return new Response('not found', { status: 404 });
    }),
  );
});

afterEach(() => vi.unstubAllGlobals());

test('board renders live tasks and opens the task detail (intent + diff)', async () => {
  render(<App />);
  const card = await screen.findByText('implement it');
  expect(screen.getByText(/In progress/)).toBeInTheDocument();

  await userEvent.click(card);
  const detail = await screen.findByTestId('task-detail');
  await waitFor(() => expect(detail).toHaveTextContent('we decided X'));
  expect(detail).toHaveTextContent('make the schema first'); // intent now shown
  expect(detail).toHaveTextContent('src/x.py');
});

test('ticket chip opens the ticket detail with intent, branch, and its tasks', async () => {
  render(<App />);
  await screen.findByText('implement it');
  await userEvent.click(screen.getByRole('button', { name: 'Feature' }));
  const detail = await screen.findByTestId('ticket-detail');
  await waitFor(() => expect(detail).toHaveTextContent('build the card input feature'));
  expect(detail).toHaveTextContent('feature/x');
  expect(detail).toHaveTextContent('implement it');

  // drill down: task row inside the ticket opens the task detail
  await userEvent.click(within(detail).getByRole('button', { name: /implement it/ }));
  expect(await screen.findByTestId('task-detail')).toBeInTheDocument();
});

test('theme toggle flips dark/light and persists', async () => {
  render(<App />);
  await screen.findByText('implement it');
  expect(document.documentElement.dataset.theme).toBe('dark');
  await userEvent.click(screen.getByRole('button', { name: '라이트 모드로 전환' }));
  expect(document.documentElement.dataset.theme).toBe('light');
  expect(localStorage.getItem('brain-theme')).toBe('light');
  await userEvent.click(screen.getByRole('button', { name: '다크 모드로 전환' }));
  expect(document.documentElement.dataset.theme).toBe('dark');
});

test('map view renders graph nodes read-only', async () => {
  render(<App />);
  await screen.findByText('implement it');
  await userEvent.click(screen.getByRole('button', { name: 'Map' }));
  expect(await screen.findByTestId('map')).toBeInTheDocument();
  expect(screen.getAllByText(/Feature/).length).toBeGreaterThan(0);
});

test('no write controls exist anywhere', async () => {
  render(<App />);
  await screen.findByText('implement it');
  const buttons = screen.getAllByRole('button').map((b) => b.textContent?.toLowerCase() ?? '');
  for (const label of ['approve', 'reject', 'save', 'steer', 'delete', 'merge']) {
    expect(buttons.some((b) => b.includes(label))).toBe(false);
  }
});
