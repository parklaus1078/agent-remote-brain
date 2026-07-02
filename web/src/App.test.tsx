import { render, screen, waitFor } from '@testing-library/react';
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

const DETAIL = {
  node: { id: 'p-1-s1', title: 'implement it', status: 'in_progress', data: {} },
  diff: [{ path: 'src/x.py', patch: '@@ -0,0 +1 @@\n+x = 1' }],
  decision: 'we decided X',
  acceptance: [],
};

beforeEach(() => {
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
      if (path.includes('/task/')) return new Response(JSON.stringify(DETAIL));
      return new Response('not found', { status: 404 });
    }),
  );
});

afterEach(() => vi.unstubAllGlobals());

test('board renders live tasks and opens the detail panel', async () => {
  render(<App />);
  const card = await screen.findByText('implement it');
  expect(screen.getByText(/In progress/)).toBeInTheDocument();

  await userEvent.click(card);
  const detail = await screen.findByTestId('task-detail');
  await waitFor(() => expect(detail).toHaveTextContent('we decided X'));
  expect(detail).toHaveTextContent('src/x.py');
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
  for (const label of ['approve', 'reject', 'save', 'steer', 'plan', 'delete']) {
    expect(buttons.some((b) => b.includes(label))).toBe(false);
  }
});
