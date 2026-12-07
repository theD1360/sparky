import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import Markdown from './Markdown';
import ChatMessage from './ChatMessage';
import CitationChip from './CitationChip';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1' }, token: 't' }),
}));

const docs = [
  { id: 'd1', filename: 'oncall-runbook.md', chat_id: 'other', uploaded_at: '2026-12-01T10:00:00Z' },
  { id: 'd2', filename: 'dup.md', chat_id: 'other', uploaded_at: '2026-12-05T10:00:00Z' },
  { id: 'd3', filename: 'dup.md', chat_id: 'c9', uploaded_at: '2026-12-01T10:00:00Z' },
  { id: 'd4', filename: 'Mixed.MD', chat_id: null, uploaded_at: '2026-12-01T10:00:00Z' },
];

const renderIt = (ui, path = '/chat/c9') => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/chat/:chatId" element={ui} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchDocuments.mockResolvedValue(docs);
});

test('a resolved citation links to the passage in the viewer', async () => {
  renderIt(<CitationChip file="oncall-runbook.md" passage="2" />);
  const link = await screen.findByRole('link', { name: 'Open oncall-runbook.md passage 2' });
  expect(link).toHaveAttribute('href', '/documents/d1#p-2');
  expect(link).toHaveTextContent('oncall-runbook.md §2');
});

test('no section means no hash; matching falls back to case-insensitive', async () => {
  renderIt(<CitationChip file="mixed.md" passage="" />);
  const link = await screen.findByRole('link', { name: 'Open mixed.md' });
  expect(link).toHaveAttribute('href', '/documents/d4');
});

test('duplicate filenames prefer the current chat, else the newest', async () => {
  renderIt(<CitationChip file="dup.md" passage="1" />);
  expect(await screen.findByRole('link', { name: /Open dup.md/ })).toHaveAttribute('href', '/documents/d3#p-1');
});

test('duplicate filenames outside the chat pick the most recently uploaded', async () => {
  renderIt(<CitationChip file="dup.md" passage="1" />, '/chat/zzz');
  expect(await screen.findByRole('link', { name: /Open dup.md/ })).toHaveAttribute('href', '/documents/d2#p-1');
});

test('an unknown document renders a muted, unlinked pill', async () => {
  renderIt(<CitationChip file="gone.md" passage="1" />);
  const pill = await screen.findByTitle('Not in your documents');
  expect(pill).toHaveTextContent('gone.md §1');
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

test('hovering shows the passage preview, fetched lazily', async () => {
  api.fetchDocument.mockResolvedValue({
    id: 'd1',
    passages: [{ index: 1, passage: 2, heading: 'Escalation', text: 'Page the secondary after 10 minutes.' }],
  });
  renderIt(<CitationChip file="oncall-runbook.md" passage="2" />);
  const link = await screen.findByRole('link');
  expect(api.fetchDocument).not.toHaveBeenCalled();
  fireEvent.mouseOver(link);
  expect(await screen.findByText('Loading…')).toBeInTheDocument();
  expect(await screen.findByText('Escalation')).toBeInTheDocument();
  expect(screen.getByText('Page the secondary after 10 minutes.')).toBeInTheDocument();
  expect(api.fetchDocument).toHaveBeenCalledWith('d1');
});

test('Markdown renders citations only when asked, and leaves code alone', async () => {
  renderIt(<Markdown citations>{'See [oncall-runbook.md §2] and `[oncall-runbook.md §2]`.'}</Markdown>);
  expect(await screen.findByRole('link', { name: 'Open oncall-runbook.md passage 2' })).toBeInTheDocument();
  expect(screen.getAllByRole('link')).toHaveLength(1);
  expect(screen.getByText('[oncall-runbook.md §2]')).toBeInTheDocument();
});

test('Markdown without the flag keeps plain text and fetches no documents', () => {
  renderIt(<Markdown>{'See [oncall-runbook.md §2]'}</Markdown>);
  expect(screen.getByText('See [oncall-runbook.md §2]')).toBeInTheDocument();
  expect(api.fetchDocuments).not.toHaveBeenCalled();
});

test('assistant chat messages link their citations', async () => {
  renderIt(<ChatMessage role="assistant" text='Per [oncall-runbook.md §2], page them.' />);
  expect(await screen.findByRole('link', { name: 'Open oncall-runbook.md passage 2' })).toHaveAttribute(
    'href',
    '/documents/d1#p-2'
  );
});
