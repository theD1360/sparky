import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import { AttachmentCard, AttachmentDescription, AttachmentMenu, AttachmentThumb } from './attachments';
import { attachmentProblem } from '../../utils/attachments';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1' }, token: 't' }),
}));

const Loc = () => <div data-testid="loc">{useLocation().pathname}</div>;

const wrap = (ui) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/chat']}>
          <Routes>
            <Route path="*" element={<>{ui}<Loc /></>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  global.URL.createObjectURL = jest.fn(() => 'blob:thumb');
  global.URL.revokeObjectURL = jest.fn();
  api.fetchDocumentCollections.mockResolvedValue([{ id: 'c1', name: 'Reports', documents: 0, created_at: '' }]);
});

test('validates type and size client-side', () => {
  expect(attachmentProblem({ name: 'a.png', size: 5 })).toBeNull();
  expect(attachmentProblem({ name: 'a.exe', size: 5 })).toMatch(/Unsupported file type/);
  expect(attachmentProblem({ name: 'a.pdf', size: 11 * 1024 * 1024 })).toMatch(/10 MB/);
});

test('image thumbnail is fetched as a blob and shown through an object URL', async () => {
  const blob = new Blob(['x']);
  api.fetchFileThumbnail.mockResolvedValue(blob);
  const { container } = wrap(<AttachmentThumb file={{ name: 'p.png', file_id: 'doc-1' }} />);
  // eslint-disable-next-line testing-library/no-container, testing-library/no-node-access -- decorative img (alt="") has no accessible name
  await waitFor(() => expect(container.querySelector('img')).toHaveAttribute('src', 'blob:thumb'));
  expect(api.fetchFileThumbnail).toHaveBeenCalledWith('doc-1');
});

test('a legacy file: id still gets its thumbnail through the same blob path', async () => {
  api.fetchFileThumbnail.mockResolvedValue(new Blob(['x']));
  const { container } = wrap(<AttachmentThumb file={{ name: 'old.jpg', file_id: 'file:abc' }} />);
  // eslint-disable-next-line testing-library/no-container, testing-library/no-node-access -- decorative img (alt="") has no accessible name
  await waitFor(() => expect(container.querySelector('img')).toBeInTheDocument());
  expect(api.fetchFileThumbnail).toHaveBeenCalledWith('file:abc');
});

test('non-images fetch no thumbnail', () => {
  wrap(<AttachmentThumb file={{ name: 'a.txt', file_id: 'doc-1' }} fallback={<span>icon</span>} />);
  expect(api.fetchFileThumbnail).not.toHaveBeenCalled();
  expect(screen.getByText('icon')).toBeInTheDocument();
});

test('description is labelled as model-written and possibly wrong, never "AI analysis"', () => {
  wrap(<AttachmentDescription description="A red car" />);
  expect(screen.getByText(/Model-written description — may be wrong/)).toBeInTheDocument();
  expect(screen.getByText('A red car')).toBeInTheDocument();
  expect(screen.queryByText(/AI analysis/i)).toBeNull();
});

test('no description renders nothing', () => {
  wrap(<AttachmentDescription description={null} />);
  expect(screen.queryByText(/Model-written description/)).toBeNull();
});

test('keep dialog picks a collection and calls keep; the menu then says Kept in library', async () => {
  api.keepDocument.mockResolvedValue({ id: 'doc-1', kept: true });
  wrap(<AttachmentMenu file={{ name: 'a.txt', file_id: 'doc-1' }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Options for a.txt' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Keep in library' }));
  const dialog = await screen.findByRole('dialog');
  await within(dialog).findByRole('option', { name: 'Reports' });
  fireEvent.change(within(dialog).getByLabelText('Collection'), { target: { value: 'c1' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Keep' }));
  await waitFor(() => expect(api.keepDocument).toHaveBeenCalledWith('doc-1', true, 'c1'));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  fireEvent.click(screen.getByRole('button', { name: 'Options for a.txt' }));
  expect(await screen.findByRole('menuitem', { name: 'Kept in library' })).toHaveAttribute('aria-disabled', 'true');
});

test('Unsorted keeps with a null collection', async () => {
  api.keepDocument.mockResolvedValue({ id: 'doc-1', kept: true });
  wrap(<AttachmentMenu file={{ name: 'a.txt', file_id: 'doc-1' }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Options for a.txt' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Keep in library' }));
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Keep' }));
  await waitFor(() => expect(api.keepDocument).toHaveBeenCalledWith('doc-1', true, null));
});

test('Download fetches the original through the document file endpoint', async () => {
  const blob = new Blob(['x']);
  api.fetchDocumentFile.mockResolvedValue(blob);
  const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  wrap(<AttachmentMenu file={{ name: 'a.txt', file_id: 'doc-1' }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Options for a.txt' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Download' }));
  await waitFor(() => expect(click).toHaveBeenCalled());
  expect(api.fetchDocumentFile).toHaveBeenCalledWith('doc-1');
  click.mockRestore();
});

test('legacy file: attachments get no menu', () => {
  wrap(<AttachmentMenu file={{ name: 'old.jpg', file_id: 'file:abc' }} />);
  expect(screen.queryByRole('button', { name: /Options for/ })).toBeNull();
});

test('an attachment that is already kept shows Kept in library right away', async () => {
  wrap(<AttachmentMenu file={{ name: 'a.txt', file_id: 'doc-1', kept: true }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Options for a.txt' }));
  expect(await screen.findByRole('menuitem', { name: 'Kept in library' })).toHaveAttribute('aria-disabled', 'true');
  expect(screen.queryByRole('menuitem', { name: 'Keep in library' })).toBeNull();
});

test('Open navigates to the in-app viewer', async () => {
  wrap(<AttachmentMenu file={{ name: 'a.txt', file_id: 'doc-1' }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Options for a.txt' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Open' }));
  expect(screen.getByTestId('loc')).toHaveTextContent('/documents/doc-1');
});

describe('AttachmentCard', () => {
  const img = { name: 'p.png', file_id: 'doc-1', description: 'A red car' };

  test('image tile has a preview button and no inline description', async () => {
    api.fetchFileThumbnail.mockResolvedValue(new Blob(['x']));
    wrap(<AttachmentCard file={img} variant="message" />);
    expect(await screen.findByRole('button', { name: 'Preview p.png' })).toBeInTheDocument();
    expect(screen.queryByText('A red car')).toBeNull();
    expect(screen.queryByText(/Model-written description/)).toBeNull();
    expect(screen.getByText('p.png')).toBeInTheDocument();
  });

  test('lightbox shows the original, the filename title and the labelled collapsible description', async () => {
    api.fetchFileThumbnail.mockResolvedValue(new Blob(['x']));
    api.fetchDocumentFile.mockResolvedValue(new Blob(['orig']));
    global.URL.createObjectURL = jest.fn((b) => (b.size === 4 ? 'blob:orig' : 'blob:thumb'));
    wrap(<AttachmentCard file={img} variant="message" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Preview p.png' }));
    const dialog = await screen.findByRole('dialog', { name: 'p.png' });
    await waitFor(() => expect(within(dialog).getByRole('img', { name: 'p.png' })).toHaveAttribute('src', 'blob:orig'));
    expect(api.fetchDocumentFile).toHaveBeenCalledWith('doc-1');
    expect(screen.queryByText('A red car')).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: /Model-written description — may be wrong/ }));
    expect(await within(dialog).findByText('A red car')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close preview' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:orig');
  });

  test('legacy ids use the thumbnail only', async () => {
    api.fetchFileThumbnail.mockResolvedValue(new Blob(['x']));
    wrap(<AttachmentCard file={{ name: 'old.jpg', file_id: 'file:abc' }} variant="message" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Preview old.jpg' }));
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(within(dialog).getByRole('img', { name: 'old.jpg' })).toHaveAttribute('src', 'blob:thumb'));
    expect(api.fetchDocumentFile).not.toHaveBeenCalled();
  });

  test('View description in the menu opens the lightbox with the label and text', async () => {
    api.fetchFileThumbnail.mockResolvedValue(new Blob(['x']));
    api.fetchDocumentFile.mockResolvedValue(new Blob(['orig']));
    wrap(<AttachmentCard file={img} variant="message" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Options for p.png' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'View description' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Model-written description — may be wrong/)).toBeInTheDocument();
    expect(await within(dialog).findByText('A red car')).toBeInTheDocument();
  });

  test('non-image card shows extension, size and a description dialog from the menu', async () => {
    wrap(<AttachmentCard file={{ name: 'r.pdf', file_id: 'doc-2', size: 2048, description: 'About sales' }} variant="message" />);
    expect(screen.getByText('PDF \u00b7 2 KB')).toBeInTheDocument();
    expect(screen.queryByText('About sales')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Options for r.pdf' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'View description' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Model-written description — may be wrong/)).toBeInTheDocument();
    expect(within(dialog).getByText('About sales')).toBeInTheDocument();
  });

  test('no View description item without a description', async () => {
    wrap(<AttachmentCard file={{ name: 'r.pdf', file_id: 'doc-2' }} variant="message" />);
    fireEvent.click(screen.getByRole('button', { name: 'Options for r.pdf' }));
    await screen.findByRole('menuitem', { name: 'Open' });
    expect(screen.queryByRole('menuitem', { name: 'View description' })).toBeNull();
  });

  test('composer: remove works, uploading and failed states', () => {
    const onRemove = jest.fn();
    wrap(<AttachmentCard file={{ id: 'x1', name: 'a.txt', file_id: 'doc-1' }} variant="composer" onRemove={onRemove} />);
    fireEvent.click(screen.getByRole('button', { name: 'Remove a.txt' }));
    expect(onRemove).toHaveBeenCalledWith('x1');
    wrap(<AttachmentCard file={{ id: 'x2', name: 'b.png', uploading: true }} variant="composer" onRemove={onRemove} />);
    expect(screen.getByRole('progressbar', { name: 'Uploading' })).toBeInTheDocument();
    wrap(<AttachmentCard file={{ id: 'x3', name: 'c.pdf', error: 'Too big' }} variant="composer" onRemove={onRemove} />);
    expect(screen.getByText('c.pdf (failed)')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove c.pdf' })).toBeInTheDocument();
  });
});
