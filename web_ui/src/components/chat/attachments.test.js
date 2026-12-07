import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import { AttachmentDescription, AttachmentMenu, AttachmentThumb } from './attachments';
import { attachmentProblem } from '../../utils/attachments';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1' }, token: 't' }),
}));

const wrap = (ui) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>{ui}</QueryClientProvider>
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
  await waitFor(() => expect(container.querySelector('img')).toHaveAttribute('src', 'blob:thumb'));
  expect(api.fetchFileThumbnail).toHaveBeenCalledWith('doc-1');
});

test('a legacy file: id still gets its thumbnail through the same blob path', async () => {
  api.fetchFileThumbnail.mockResolvedValue(new Blob(['x']));
  const { container } = wrap(<AttachmentThumb file={{ name: 'old.jpg', file_id: 'file:abc' }} />);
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
  const { container } = wrap(<AttachmentDescription description={null} />);
  expect(container).toBeEmptyDOMElement();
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
