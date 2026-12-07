import React from 'react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../services/api';
import { createAppTheme } from '../styles/themes';
import DocumentViewer from './DocumentViewer';

jest.mock('../services/api');
jest.mock('../components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const doc = (over = {}) => ({
  id: 'd1',
  filename: 'notes.md',
  ext: 'md',
  chunks: 3,
  chars: 900,
  bytes: 2048,
  stored: true,
  source: 'uploaded',
  uploaded_at: '2026-12-01T10:00:00Z',
  passages: [
    { index: 0, passage: 1, heading: 'Intro', text: 'First passage text' },
    { index: 1, passage: 2, heading: null, text: 'Second **bold** passage' },
    { index: 2, passage: 3, heading: 'End', text: 'Third passage text' },
  ],
  ...over,
});

const renderPage = (entry = '/documents/d1') => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[entry]}>
          <Routes>
            <Route path="/documents/:docId" element={<DocumentViewer />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  global.URL.createObjectURL = jest.fn(() => 'blob:abc');
  global.URL.revokeObjectURL = jest.fn();
});

test('the Original tab renders a markdown file and Passages lists every passage', async () => {
  api.fetchDocument.mockResolvedValue(doc());
  api.fetchDocumentFile.mockResolvedValue(new Blob(['# Big title\n\nSome *body*']));
  renderPage();
  expect(await screen.findByRole('heading', { name: 'notes.md' })).toBeInTheDocument();
  expect(screen.getByText(/3 passages/)).toBeInTheDocument();
  expect(await screen.findByRole('heading', { name: 'Big title' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Passages' }));
  expect(await screen.findByText('First passage text')).toBeInTheDocument();
  expect(screen.getByText('§2')).toBeInTheDocument();
  expect(screen.getByText('Intro')).toBeInTheDocument();
  expect(screen.getByText('bold').tagName).toBe('STRONG');
  expect(screen.getByRole('button', { name: 'Download' })).toBeInTheDocument();
});

test('a docx has no Original tab and opens on Passages', async () => {
  api.fetchDocument.mockResolvedValue(doc({ filename: 'plan.docx', ext: 'docx' }));
  renderPage();
  expect(await screen.findByText('First passage text')).toBeInTheDocument();
  expect(screen.queryByRole('tab', { name: 'Original' })).toBeNull();
  expect(screen.getByRole('tab', { name: 'Passages' })).toBeInTheDocument();
  expect(api.fetchDocumentFile).not.toHaveBeenCalled();
});

test('a document that was not kept has no Original tab or Download', async () => {
  api.fetchDocument.mockResolvedValue(doc({ stored: false }));
  renderPage();
  expect(await screen.findByText('First passage text')).toBeInTheDocument();
  expect(screen.queryByRole('tab', { name: 'Original' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Download' })).toBeNull();
});

test('#p-2 opens Passages and highlights that passage', async () => {
  api.fetchDocument.mockResolvedValue(doc());
  api.fetchDocumentFile.mockResolvedValue(new Blob(['x']));
  const scroll = jest.fn();
  Element.prototype.scrollIntoView = scroll;
  renderPage('/documents/d1#p-2');
  await screen.findByText('First passage text');
  // eslint-disable-next-line testing-library/no-node-access -- the #p-N anchor ids are what the URL hash targets
  const target = document.getElementById('p-2');
  expect(target).toHaveAttribute('data-active', 'true');
  // eslint-disable-next-line testing-library/no-node-access
  expect(document.getElementById('p-1')).not.toHaveAttribute('data-active');
  expect(screen.getByRole('tab', { name: 'Passages' })).toHaveAttribute('aria-selected', 'true');
  await waitFor(() => expect(scroll).toHaveBeenCalled());
  delete Element.prototype.scrollIntoView;
});

test('a 404 shows the not-found state with a link back', async () => {
  api.fetchDocument.mockRejectedValue(Object.assign(new Error('Not found'), { status: 404 }));
  renderPage();
  expect(await screen.findByText('Document not found')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Back to documents' })).toHaveAttribute('href', '/documents');
});

test('another failure shows an error with retry', async () => {
  api.fetchDocument.mockRejectedValueOnce(Object.assign(new Error('boom'), { status: 500, detail: 'Server is down' }));
  renderPage();
  expect(await screen.findByText('Server is down')).toBeInTheDocument();
  api.fetchDocument.mockResolvedValue(doc({ stored: false }));
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('First passage text')).toBeInTheDocument();
});
