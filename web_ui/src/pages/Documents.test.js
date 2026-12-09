import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../services/api';
import { createAppTheme } from '../styles/themes';
import Documents from './Documents';

jest.mock('../services/api');
jest.mock('../components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const doc = (over = {}) => ({ id: 'd1', filename: 'report.pdf', chunks: 12, chars: 24000, uploaded_at: '2026-12-01T10:00:00Z', ...over });

const Where = () => <div data-testid="where">{useLocation().pathname}</div>;

const renderPage = (path = '/documents') => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[path]}>
          <Documents />
          <Routes>
            <Route path="/chat/:id" element={<Where />} />
            <Route path="/documents/:docId" element={<Where />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
};

const file = (name, size = 10) => {
  const f = new File(['x'], name, { type: 'text/plain' });
  Object.defineProperty(f, 'size', { value: size });
  return f;
};
const pick = (...files) => fireEvent.change(screen.getByTestId('file-input'), { target: { files } });

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchDocumentCollections.mockResolvedValue([]);
  api.fetchMyTeams.mockResolvedValue({ teams: [] });
});

test('shows a skeleton while loading', () => {
  api.fetchDocuments.mockReturnValue(new Promise(() => {}));
  renderPage();
  expect(screen.getByLabelText('Loading documents')).toBeInTheDocument();
});

test('shows an error with retry', async () => {
  api.fetchDocuments.mockRejectedValueOnce(Object.assign(new Error('boom'), { detail: 'Server is down' }));
  renderPage();
  expect(await screen.findByText('Server is down')).toBeInTheDocument();
  api.fetchDocuments.mockResolvedValue([doc()]);
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('report.pdf')).toBeInTheDocument();
});

test('lists documents with passages and size', async () => {
  api.fetchDocuments.mockResolvedValue([doc(), doc({ id: 'd2', filename: 'notes.md', chunks: 1, chars: 800 })]);
  renderPage();
  expect(await screen.findByText('report.pdf')).toBeInTheDocument();
  expect(screen.getByText(/12 passages · 24k characters/)).toBeInTheDocument();
  expect(screen.getByText(/1 passage · 800 characters/)).toBeInTheDocument();
});

test('empty state', async () => {
  api.fetchDocuments.mockResolvedValue([]);
  renderPage();
  expect(await screen.findByText('No documents yet')).toBeInTheDocument();
});

test('uploads sequentially and reports created and unchanged', async () => {
  api.fetchDocuments.mockResolvedValue([]);
  api.uploadDocument
    .mockResolvedValueOnce({ id: 'a', filename: 'a.txt', status: 'created', chunks: 3 })
    .mockResolvedValueOnce({ id: 'b', filename: 'b.txt', status: 'unchanged', chunks: 2 });
  renderPage();
  await screen.findByText('No documents yet');
  pick(file('a.txt'), file('b.txt'));
  expect(await screen.findByText('Uploaded (3 passages)')).toBeInTheDocument();
  expect(await screen.findByText('Already uploaded (in Unsorted)')).toBeInTheDocument();
  expect(api.uploadDocument).toHaveBeenCalledTimes(2);
  await waitFor(() => expect(api.fetchDocuments).toHaveBeenCalledTimes(3));
});

test('shows the server message when an upload fails', async () => {
  api.fetchDocuments.mockResolvedValue([]);
  api.uploadDocument.mockRejectedValue(Object.assign(new Error('x'), { detail: 'Document limit reached' }));
  renderPage();
  await screen.findByText('No documents yet');
  pick(file('a.txt'));
  expect(await screen.findByText('Document limit reached')).toBeInTheDocument();
});

test('rejects a wrong extension or an oversized file without sending it', async () => {
  api.fetchDocuments.mockResolvedValue([]);
  renderPage();
  await screen.findByText('No documents yet');
  pick(file('a.exe'), file('big.pdf', 11 * 1024 * 1024));
  expect(await screen.findByText(/Unsupported file type/)).toBeInTheDocument();
  expect(screen.getByText('File is larger than 10 MB.')).toBeInTheDocument();
  expect(api.uploadDocument).not.toHaveBeenCalled();
});

test('accepts files dropped on the zone', async () => {
  api.fetchDocuments.mockResolvedValue([]);
  api.uploadDocument.mockResolvedValue({ id: 'a', filename: 'a.md', status: 'created', chunks: 1 });
  renderPage();
  await screen.findByText('No documents yet');
  fireEvent.drop(screen.getByTestId('drop-zone'), { dataTransfer: { files: [file('a.md')] } });
  expect(await screen.findByText('Uploaded (1 passage)')).toBeInTheDocument();
});

test('delete asks for confirmation first', async () => {
  api.fetchDocuments.mockResolvedValue([doc()]);
  api.deleteDocument.mockResolvedValue({ deleted: true, id: 'd1' });
  renderPage();
  fireEvent.click(await screen.findByRole('button', { name: 'Options for report.pdf' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }));
  const dialog = await screen.findByRole('dialog');
  expect(api.deleteDocument).not.toHaveBeenCalled();
  api.fetchDocuments.mockResolvedValue([]);
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteDocument).toHaveBeenCalledWith('d1'));
  expect(await screen.findByText('No documents yet')).toBeInTheDocument();
});

describe('search', () => {
  const hit = (over = {}) => ({ doc_id: 'd1', filename: 'report.pdf', chunk_index: 2, passage: 3, heading: 'Budget', text: 'The annual budget grew.', similarity: 0.8123, score: 1, ...over });
  const search = (q) => {
    fireEvent.change(screen.getByLabelText('Search documents'), { target: { value: q } });
    fireEvent.submit(screen.getByRole('search'));
  };
  const openOptions = () => fireEvent.click(screen.getByRole('button', { name: 'Search options' }));

  test('submit renders hits with section number, heading, similarity and highlight', async () => {
    api.fetchDocuments.mockResolvedValue([doc()]);
    api.searchDocuments.mockResolvedValue([hit()]);
    renderPage();
    await screen.findByText('report.pdf');
    search('budget');
    expect(await screen.findByText('report.pdf §3')).toBeInTheDocument();
    expect(screen.getByText('Budget')).toBeInTheDocument();
    expect(screen.getByText('similarity 0.81')).toBeInTheDocument();
    expect(screen.getByText('1 passage for “budget”')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Documents' })).toBeNull();
    expect(screen.getByText('budget', { selector: 'mark' })).toBeInTheDocument();
    expect(api.searchDocuments).toHaveBeenCalledWith('budget', { k: 10, mode: 'hybrid', includeGenerated: true });
  });

  test('does not search while typing, and the mode toggle changes the call', async () => {
    api.fetchDocuments.mockResolvedValue([doc()]);
    api.searchDocuments.mockResolvedValue([]);
    renderPage();
    await screen.findByText('report.pdf');
    fireEvent.change(screen.getByLabelText('Search documents'), { target: { value: 'abc' } });
    expect(api.searchDocuments).not.toHaveBeenCalled();
    openOptions();
    fireEvent.click(await screen.findByRole('button', { name: 'Meaning only' }));
    fireEvent.keyDown(screen.getByRole('presentation'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('presentation')).toBeNull());
    fireEvent.submit(screen.getByRole('search'));
    await waitFor(() => expect(api.searchDocuments).toHaveBeenCalledWith('abc', { k: 10, mode: 'vector', includeGenerated: true }));
  });

  test('empty result message', async () => {
    api.fetchDocuments.mockResolvedValue([doc()]);
    api.searchDocuments.mockResolvedValue([]);
    renderPage();
    await screen.findByText('report.pdf');
    search('zzz');
    expect(await screen.findByText('No matching passages in your documents.')).toBeInTheDocument();
  });

  test('shows the error detail', async () => {
    api.fetchDocuments.mockResolvedValue([doc()]);
    api.searchDocuments.mockRejectedValue(Object.assign(new Error('x'), { detail: 'Embeddings are unavailable' }));
    renderPage();
    await screen.findByText('report.pdf');
    search('budget');
    expect(await screen.findByText('Embeddings are unavailable')).toBeInTheDocument();
  });

  test('filters the list by filename as you type and clears', async () => {
    api.fetchDocuments.mockResolvedValue([doc(), doc({ id: 'd2', filename: 'notes.md' })]);
    renderPage();
    await screen.findByText('notes.md');
    fireEvent.change(screen.getByLabelText('Search documents'), { target: { value: 'NOTES' } });
    expect(screen.queryByText('report.pdf')).toBeNull();
    expect(screen.getByText('notes.md')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear search' }));
    expect(screen.getByText('report.pdf')).toBeInTheDocument();
  });

  test('Clear in the results header brings the document list back', async () => {
    api.fetchDocuments.mockResolvedValue([doc()]);
    api.searchDocuments.mockResolvedValue([hit()]);
    renderPage();
    await screen.findByText('report.pdf');
    search('budget');
    await screen.findByText('report.pdf §3');
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    expect(await screen.findByRole('list', { name: 'Documents' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Search results' })).toBeNull();
  });

  test('long passages collapse behind Show more', async () => {
    api.fetchDocuments.mockResolvedValue([doc()]);
    api.searchDocuments.mockResolvedValue([hit({ text: 'word '.repeat(200) })]);
    renderPage();
    await screen.findByText('report.pdf');
    search('word');
    fireEvent.click(await screen.findByRole('button', { name: 'Show more' }));
    expect(screen.getByRole('button', { name: 'Show less' })).toBeInTheDocument();
  });
});

describe('collections', () => {
  const col = (over = {}) => ({ id: 'c1', name: 'Reports', documents: 1, created_at: '2026-12-01T10:00:00Z', ...over });
  const docs = () => [
    doc({ id: 'd1', filename: 'q3.pdf', collection_id: 'c1', stored: true, bytes: 2048 }),
    doc({ id: 'd2', filename: 'loose.md', collection_id: null, stored: false, bytes: null }),
  ];
  const setup = async () => {
    api.fetchDocuments.mockResolvedValue(docs());
    api.fetchDocumentCollections.mockResolvedValue([col(), col({ id: 'c2', name: 'Notes', documents: 0 })]);
    renderPage();
    await screen.findByText('q3.pdf');
    await screen.findByRole('button', { name: /^Reports/ });
  };

  test('lists collections with counts, shows chips on All and filters on select', async () => {
    await setup();
    expect(screen.getByRole('button', { name: /^All\s*2/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Unsorted\s*1/ })).toBeInTheDocument();
    expect(screen.getByText('2 KB', { exact: false })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Unsorted/ }));
    expect(screen.queryByText('q3.pdf')).toBeNull();
    expect(screen.getByText('loose.md')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Reports/ }));
    expect(screen.getByText('q3.pdf')).toBeInTheDocument();
    expect(screen.queryByText('loose.md')).toBeNull();
    expect(screen.getByLabelText('Search documents')).toHaveAttribute('placeholder', 'Search in Reports');
  });

  test('creates a collection and shows a 409 detail', async () => {
    await setup();
    api.createDocumentCollection.mockRejectedValueOnce(Object.assign(new Error('x'), { detail: 'A collection with that name exists' }));
    fireEvent.click(screen.getByRole('button', { name: 'New collection' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'reports' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    expect(await within(dialog).findByText('A collection with that name exists')).toBeInTheDocument();
    api.createDocumentCollection.mockResolvedValueOnce(col({ id: 'c3', name: 'Fresh' }));
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Fresh' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    await waitFor(() => expect(api.createDocumentCollection).toHaveBeenLastCalledWith('Fresh'));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  test('renames a collection', async () => {
    await setup();
    api.renameDocumentCollection.mockResolvedValue(col({ name: 'Reports 2' }));
    fireEvent.click(screen.getByRole('button', { name: 'Options for Reports' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Rename' }));
    const dialog = await screen.findByRole('dialog');
    const input = within(dialog).getByLabelText('Name');
    expect(input).toHaveValue('Reports');
    fireEvent.change(input, { target: { value: 'Reports 2' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.renameDocumentCollection).toHaveBeenCalledWith('c1', 'Reports 2'));
  });

  test('deletes a collection after a confirm that says documents move to Unsorted', async () => {
    await setup();
    api.deleteDocumentCollection.mockResolvedValue({ deleted: true, id: 'c1', moved: 1 });
    fireEvent.click(screen.getByRole('button', { name: /^Reports/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Options for Reports' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/move to Unsorted/)).toBeInTheDocument();
    expect(api.deleteDocumentCollection).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(api.deleteDocumentCollection).toHaveBeenCalledWith('c1'));
    // the deleted collection was selected: the page falls back to All
    await waitFor(() => expect(screen.getByLabelText('Search documents')).toHaveAttribute('placeholder', 'Search names or passages…'));
  });

  test('uploads into the selected collection and says where an unchanged file already is', async () => {
    await setup();
    fireEvent.click(screen.getByRole('button', { name: /^Reports/ }));
    api.uploadDocument.mockResolvedValue({ id: 'd9', filename: 'a.txt', status: 'unchanged', chunks: 1, collection_id: 'c2' });
    pick(file('a.txt'));
    expect(await screen.findByText('Already uploaded (in Notes)')).toBeInTheDocument();
    expect(api.uploadDocument).toHaveBeenCalledWith(expect.any(File), 'c1');
  });

  test('uploads into Unsorted when All is selected', async () => {
    await setup();
    api.uploadDocument.mockResolvedValue({ id: 'd9', filename: 'a.txt', status: 'created', chunks: 1, collection_id: null });
    pick(file('a.txt'));
    await screen.findByText('Uploaded (1 passage)');
    expect(api.uploadDocument).toHaveBeenCalledWith(expect.any(File), null);
  });

  test('the drag overlay names the target collection', async () => {
    await setup();
    fireEvent.click(screen.getByRole('button', { name: /^Reports/ }));
    fireEvent.dragEnter(screen.getByTestId('drop-zone'), { dataTransfer: { types: ['Files'] } });
    expect(screen.getByText('Drop files to upload to Reports')).toBeInTheDocument();
    fireEvent.dragLeave(screen.getByTestId('drop-zone'), { dataTransfer: { types: ['Files'] } });
    expect(screen.queryByText(/Drop files to upload/)).toBeNull();
  });

  test('moves a document to another collection', async () => {
    await setup();
    api.moveDocument.mockResolvedValue(doc({ id: 'd2', collection_id: 'c2' }));
    fireEvent.click(screen.getByRole('button', { name: 'Options for loose.md' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: /Move to/ }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Collection'), { target: { value: 'c2' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Move' }));
    await waitFor(() => expect(api.moveDocument).toHaveBeenCalledWith('d2', 'c2'));
  });

  test('downloads a stored original through an authenticated blob', async () => {
    await setup();
    const blob = new Blob(['x']);
    api.fetchDocumentFile.mockResolvedValue(blob);
    global.URL.createObjectURL = jest.fn(() => 'blob:abc');
    global.URL.revokeObjectURL = jest.fn();
    const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    fireEvent.click(screen.getByRole('button', { name: 'Options for q3.pdf' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Download' }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(api.fetchDocumentFile).toHaveBeenCalledWith('d1');
    expect(global.URL.createObjectURL).toHaveBeenCalledWith(blob);
    click.mockRestore();
  });

  test('Open navigates to the viewer, even when the original was not kept', async () => {
    await setup();
    fireEvent.click(screen.getByRole('button', { name: 'Options for loose.md' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Open' }));
    expect(await screen.findByTestId('where')).toHaveTextContent('/documents/d2');
    expect(api.fetchDocumentFile).not.toHaveBeenCalled();
  });

  test('filenames link to the viewer', async () => {
    await setup();
    expect(screen.getByRole('link', { name: 'q3.pdf' })).toHaveAttribute('href', '/documents/d1');
  });

  test('download is disabled when the original was not kept', async () => {
    await setup();
    fireEvent.click(screen.getByRole('button', { name: 'Options for loose.md' }));
    expect(await screen.findByRole('menuitem', { name: 'Download' })).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByRole('menuitem', { name: 'Open' })).not.toHaveAttribute('aria-disabled', 'true');
  });

  test('search is scoped to the selected collection and hits carry a collection chip', async () => {
    await setup();
    api.searchDocuments.mockResolvedValue([
      { doc_id: 'd1', filename: 'q3.pdf', chunk_index: 0, passage: 1, heading: null, text: 'budget text', similarity: 0.5, score: 1 },
    ]);
    fireEvent.click(screen.getByRole('button', { name: /^Reports/ }));
    fireEvent.change(screen.getByLabelText('Search documents'), { target: { value: 'budget' } });
    fireEvent.submit(screen.getByRole('search'));
    await screen.findByText('q3.pdf §1');
    const results = screen.getByRole('region', { name: 'Search results' });
    expect(within(results).getByText('Reports')).toBeInTheDocument();
    expect(api.searchDocuments).toHaveBeenCalledWith('budget', { k: 10, mode: 'hybrid', collectionId: 'c1', includeGenerated: true });
  });
});

describe('documents written by Sparky', () => {
  const gen = (over = {}) => doc({ id: 'g1', filename: 'draft.md', source: 'generated', reviewed: false, chat_id: 'chat-9', ...over });
  const up = () => doc({ id: 'u1', filename: 'mine.pdf', source: 'uploaded', reviewed: null, chat_id: null });
  const setup = async (list = [up(), gen()]) => {
    api.fetchDocuments.mockResolvedValue(list);
    renderPage();
    await screen.findByText('mine.pdf');
  };
  const docsList = () => screen.getByRole('list', { name: 'Documents' });

  test('one status label: Sparky only on generated documents, Unreviewed only while unreviewed', async () => {
    await setup([up(), gen(), gen({ id: 'g2', filename: 'ok.md', reviewed: true })]);
    const rows = within(docsList()).getAllByRole('listitem');
    expect(within(rows[0]).queryByText(/Sparky/)).toBeNull();
    expect(within(rows[1]).getByText('Sparky · Unreviewed')).toBeInTheDocument();
    expect(within(rows[2]).getByText('Sparky')).toBeInTheDocument();
    expect(within(rows[2]).queryByText(/Unreviewed/)).toBeNull();
  });

  test('origin filter', async () => {
    await setup();
    const origin = screen.getByLabelText('Origin');
    fireEvent.change(origin, { target: { value: 'uploaded' } });
    expect(screen.queryByText('draft.md')).toBeNull();
    expect(screen.getByText('mine.pdf')).toBeInTheDocument();
    fireEvent.change(origin, { target: { value: 'generated' } });
    expect(screen.queryByText('mine.pdf')).toBeNull();
    expect(screen.getByText('draft.md')).toBeInTheDocument();
  });

  test('plans: a Plans filter and a status label instead of the review label', async () => {
    const plan = (over = {}) =>
      gen({ id: 'p1', filename: 'move-blog.md', kind: 'plan', plan_status: 'draft', steps: [], ...over });
    await setup([up(), gen(), plan(), plan({ id: 'p2', filename: 'ship.md', plan_status: 'in_progress', reviewed: true })]);
    const rows = within(docsList()).getAllByRole('listitem');
    expect(within(rows[2]).getByText('Plan · Draft')).toBeInTheDocument();
    expect(within(rows[2]).queryByText(/Unreviewed/)).toBeNull();
    expect(within(rows[3]).getByText('Plan · In progress')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Origin'), { target: { value: 'plan' } });
    expect(screen.queryByText('mine.pdf')).toBeNull();
    expect(screen.queryByText('draft.md')).toBeNull();
    expect(screen.getByText('move-blog.md')).toBeInTheDocument();
    expect(screen.getByText('ship.md')).toBeInTheDocument();
    // a plan is approved in the viewer, not marked reviewed from the list
    fireEvent.click(screen.getByRole('button', { name: 'Options for move-blog.md' }));
    await screen.findByRole('menuitem', { name: 'Download' });
    expect(screen.queryByRole('menuitem', { name: /Mark as/ })).toBeNull();
  });

  test('review toggle calls the API and refetches the list', async () => {
    await setup();
    api.reviewDocument.mockResolvedValue(gen({ reviewed: true }));
    const before = api.fetchDocuments.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: 'Options for draft.md' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Mark as reviewed' }));
    await waitFor(() => expect(api.reviewDocument).toHaveBeenCalledWith('g1', true));
    await waitFor(() => expect(api.fetchDocuments.mock.calls.length).toBeGreaterThan(before));
  });

  test('uploaded documents have no review or chat items; Open chat navigates', async () => {
    await setup();
    fireEvent.click(screen.getByRole('button', { name: 'Options for mine.pdf' }));
    await screen.findByRole('menuitem', { name: 'Download' });
    expect(screen.queryByRole('menuitem', { name: /Mark as/ })).toBeNull();
    expect(screen.queryByRole('menuitem', { name: 'Open chat' })).toBeNull();
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
    fireEvent.click(screen.getByRole('button', { name: 'Options for draft.md' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Open chat' }));
    expect(await screen.findByTestId('where')).toHaveTextContent('/chat/chat-9');
  });

  test('search includes generated documents by default and the checkbox turns it off; hits get badges', async () => {
    await setup();
    api.searchDocuments.mockResolvedValue([
      { doc_id: 'g1', filename: 'draft.md', chunk_index: 0, passage: 1, heading: null, text: 'hello', similarity: 0.4, score: 1, source: 'generated', reviewed: false },
    ]);
    fireEvent.click(screen.getByRole('button', { name: 'Search options' }));
    const box = await screen.findByLabelText('Include unreviewed documents written by Sparky');
    expect(box).toBeChecked();
    fireEvent.keyDown(screen.getByRole('presentation'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('presentation')).toBeNull());
    fireEvent.change(screen.getByLabelText('Search documents'), { target: { value: 'hello' } });
    fireEvent.submit(screen.getByRole('search'));
    await waitFor(() => expect(api.searchDocuments).toHaveBeenLastCalledWith('hello', { k: 10, mode: 'hybrid', includeGenerated: true }));
    const results = await screen.findByRole('region', { name: 'Search results' });
    await within(results).findByText('draft.md §1');
    expect(within(results).getByText('Sparky · Unreviewed')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Search options' }));
    fireEvent.click(await screen.findByLabelText('Include unreviewed documents written by Sparky'));
    await waitFor(() => expect(api.searchDocuments).toHaveBeenLastCalledWith('hello', { k: 10, mode: 'hybrid', includeGenerated: false }));
  });
});

describe('chat attachments in the library', () => {
  const chat = (over = {}) => doc({ id: 'a1', filename: 'photo.png', source: 'chat_upload', kept: false, chat_id: 'chat-3', ...over });
  const setup = async (list) => {
    api.fetchDocuments.mockResolvedValue(list || [doc({ id: 'u1', filename: 'mine.pdf', source: 'uploaded' }), chat(), chat({ id: 'a2', filename: 'kept.txt', kept: true })]);
    renderPage();
    await screen.findByText('mine.pdf');
  };

  test('one label: Attachment, with not kept only when kept is false', async () => {
    await setup();
    const rows = within(screen.getByRole('list', { name: 'Documents' })).getAllByRole('listitem');
    expect(within(rows[0]).queryByText(/Attachment/)).toBeNull();
    expect(within(rows[1]).getByText('Attachment · not kept')).toBeInTheDocument();
    expect(within(rows[2]).getByText('Attachment')).toBeInTheDocument();
    expect(within(rows[2]).queryByText(/not kept/)).toBeNull();
  });

  test('origin filter has Chat attachments; Uploaded excludes them', async () => {
    await setup();
    const origin = screen.getByLabelText('Origin');
    fireEvent.change(origin, { target: { value: 'chat_upload' } });
    expect(screen.queryByText('mine.pdf')).toBeNull();
    expect(screen.getByText('photo.png')).toBeInTheDocument();
    fireEvent.change(origin, { target: { value: 'uploaded' } });
    expect(screen.queryByText('photo.png')).toBeNull();
    expect(screen.getByText('mine.pdf')).toBeInTheDocument();
  });

  test('menu: Keep in library for a not-kept one, Remove for a kept one, Open chat navigates', async () => {
    await setup();
    api.keepDocument.mockResolvedValue(chat({ kept: true }));
    fireEvent.click(screen.getByRole('button', { name: 'Options for photo.png' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Keep in library' }));
    await waitFor(() => expect(api.keepDocument).toHaveBeenCalledWith('a1', true, undefined));
    fireEvent.click(screen.getByRole('button', { name: 'Options for kept.txt' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Remove from library' }));
    await waitFor(() => expect(api.keepDocument).toHaveBeenCalledWith('a2', false, undefined));
    fireEvent.click(screen.getByRole('button', { name: 'Options for photo.png' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Open chat' }));
    expect(await screen.findByTestId('where')).toHaveTextContent('/chat/chat-3');
  });
});

describe('team collections', () => {
  const teamColl = { id: 'tc1', name: 'Policies', documents: 1, team_id: 't1', team_name: 'Acme' };
  const mine = { id: 'pc1', name: 'Notes', documents: 0, team_id: null, team_name: null };

  test('groups collections as Personal and per team, and badges team documents with the uploader', async () => {
    api.fetchDocumentCollections.mockResolvedValue([mine, teamColl]);
    api.fetchDocuments.mockResolvedValue([doc({ id: 'd9', filename: 'handbook.pdf', collection_id: 'tc1', team_id: 't1', team_name: 'Acme', uploader: 'Ann' })]);
    renderPage();
    expect(await screen.findByText('handbook.pdf')).toBeInTheDocument();
    expect(screen.getByText('Personal')).toBeInTheDocument();
    expect(screen.getAllByText('Acme').length).toBeGreaterThan(0);
    expect(screen.getByText('Team: Acme')).toBeInTheDocument();
    expect(screen.getByText(/uploaded by Ann/)).toBeInTheDocument();
  });

  test('a team filter from the URL shows a chip that clears it', async () => {
    api.fetchDocumentCollections.mockResolvedValue([mine, teamColl]);
    api.fetchDocuments.mockResolvedValue([]);
    api.fetchMyTeams.mockResolvedValue({ teams: [{ id: 't1', name: 'Acme', my_permissions: [] }] });
    renderPage('/documents?team=t1');
    expect(await screen.findByText('Showing Acme only')).toBeInTheDocument();
    expect(screen.queryByText('Notes')).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Show all documents'));
    expect(await screen.findByText('Notes')).toBeInTheDocument();
    expect(screen.queryByText('Showing Acme only')).not.toBeInTheDocument();
  });

  test('a team collection the user cannot write to has no options menu', async () => {
    api.fetchDocumentCollections.mockResolvedValue([mine, teamColl]);
    api.fetchDocuments.mockResolvedValue([]);
    api.fetchMyTeams.mockResolvedValue({ teams: [{ id: 't1', name: 'Acme', my_permissions: [] }] });
    renderPage();
    expect(await screen.findByText('Policies')).toBeInTheDocument();
    expect(screen.getByLabelText('Options for Notes')).toBeInTheDocument();
    expect(screen.queryByLabelText('Options for Policies')).not.toBeInTheDocument();
  });
});
