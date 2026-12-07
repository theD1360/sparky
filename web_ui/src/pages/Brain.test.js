import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import { MemoryRouter } from 'react-router-dom';
import * as api from '../services/api';
import { isWebGLAvailable, FILTERS_KEY, DOCUMENTS_KEY, LEGEND_KEY } from '../utils/brain';
import { createAppTheme } from '../styles/themes';
import Brain from './Brain';

const mockFlyTo = jest.fn();
const mockReset = jest.fn();

jest.mock('../services/api');
jest.mock('../components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));
jest.mock('../utils/brain', () => ({ ...jest.requireActual('../utils/brain'), isWebGLAvailable: jest.fn() }));
// three.js and the force-graph library are not run in Jest; the page is tested against this stand-in.
jest.mock('../components/brain/BrainGraph3D', () => {
  const R = require('react');
  const Mock = R.forwardRef((props, ref) => {
    R.useImperativeHandle(ref, () => ({ flyTo: mockFlyTo, resetView: mockReset }));
    return (
      <div data-testid="graph" aria-label={props.ariaLabel}>
        {props.graphData.nodes.length} nodes {props.graphData.links.length} links
        <button onClick={() => props.onSelect('n1')}>pick n1</button>
      </div>
    );
  });
  return { __esModule: true, default: Mock, GraphBoundary: ({ children }) => children };
});

const node = (id, over = {}) => ({
  id,
  namespace: 'domain',
  type: 'concept',
  label: `Label ${id}`,
  summary: `Summary ${id}`,
  weight: 0.5,
  evidence: 2,
  active: true,
  updated_at: '2026-01-01T00:00:00Z',
  x: 1,
  y: 2,
  z: 3,
  ...over,
});

const graph = (over = {}) => ({
  nodes: [
    node('n1', { label: 'Python', summary: 'A programming language', weight: 0.9 }),
    node('n2', { namespace: 'persona', type: 'preference', label: 'Likes tea', summary: 'Prefers green tea' }),
    node('n3', { namespace: 'self', type: 'lesson', label: 'Ask first', active: false }),
    node('n4', { namespace: 'persona', type: 'brand_new_type', label: 'Odd thing' }),
  ],
  links: [
    { id: 'l1', source: 'n1', target: 'n2', kind: 'edge', relation: 'related', weight: 0.5 },
    { id: 'l2', source: 'n2', target: 'n3', kind: 'similar', relation: '', weight: 0.2 },
  ],
  stats: { nodes: 4, links: 2, by_namespace: { domain: 1, persona: 2, self: 1 }, by_type: { concept: 1, preference: 1, lesson: 1, brand_new_type: 1 }, truncated: false },
  generated_at: '2026-01-01T00:00:00Z',
  ...over,
});

const detail = (over = {}, nodeOver = {}) => ({
  node: { ...node('n1', { label: 'Python', summary: 'A programming language' }), created_at: '2025-12-01T00:00:00Z', sources: [{ url: 'https://example.com/py', title: 'Python docs' }], ...nodeOver },
  neighbors: [{ id: 'n2', label: 'Likes tea', namespace: 'persona', type: 'preference', kind: 'edge', relation: 'related', direction: 'out', weight: 0.5 }],
  can_forget: true,
  ...over,
});

const renderPage = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <Brain />
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
  return { client };
};

beforeEach(() => {
  jest.resetAllMocks();
  window.localStorage.clear();
  isWebGLAvailable.mockReturnValue(false);
  api.fetchBrainGraph.mockResolvedValue(graph());
  api.fetchBrainNode.mockResolvedValue(detail());
});

describe('states', () => {
  test('skeleton while loading', () => {
    api.fetchBrainGraph.mockReturnValue(new Promise(() => {}));
    renderPage();
    expect(screen.getByLabelText('Loading the brain')).toBeInTheDocument();
  });

  test('error with retry', async () => {
    api.fetchBrainGraph.mockRejectedValueOnce(Object.assign(new Error('boom'), { detail: 'Server is down' }));
    renderPage();
    expect(await screen.findByText('Server is down')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Python')).toBeInTheDocument();
  });

  test('empty state', async () => {
    api.fetchBrainGraph.mockResolvedValue(graph({ nodes: [], links: [], stats: { nodes: 0, links: 0, truncated: false } }));
    renderPage();
    expect(await screen.findByText("Sparky hasn't learned anything yet")).toBeInTheDocument();
  });

  test('truncated notice', async () => {
    api.fetchBrainGraph.mockResolvedValue(graph({ stats: { nodes: 4, total_in_scope: 9000, links: 5, truncated: true } }));
    renderPage();
    expect(await screen.findByText('Showing the 4 strongest of 9,000 things Sparky knows.')).toBeInTheDocument();
  });

  test('without WebGL the grouped list is shown with an explanation and the toggle is disabled', async () => {
    renderPage();
    expect(await screen.findByText(/needs WebGL/)).toBeInTheDocument();
    expect(screen.queryByTestId('graph')).toBeNull();
    expect(screen.getByRole('region', { name: 'Knowledge, 1 items' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'About you, 2 items' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'List view' })).toBeDisabled();
    // unknown types render too
    expect(screen.getByRole('heading', { name: 'Brand new type' })).toBeInTheDocument();
    expect(screen.getByText(/\(pending\)/)).toBeInTheDocument();
  });
});

describe('with WebGL', () => {
  beforeEach(() => isWebGLAvailable.mockReturnValue(true));

  test('the legend lists the self reflection types next to lessons and the self cluster is connected', async () => {
    api.fetchBrainGraph.mockResolvedValue(graph({
      nodes: [
        node('s1', { namespace: 'self', type: 'lesson', label: 'Be brief' }),
        node('s2', { namespace: 'self', type: 'opinion', label: 'I think plain words win' }),
        node('s3', { namespace: 'self', type: 'interest', label: 'I like the Brain map' }),
        node('s4', { namespace: 'self', type: 'self_trait', label: 'I tend to run long' }),
        node('s5', { namespace: 'self', type: 'value', label: 'I value honesty' }),
      ],
      links: [
        { id: 'a', source: 's2', target: 's3', kind: 'similar', relation: '', weight: 0.6 },
        { id: 'b', source: 's3', target: 's4', kind: 'similar', relation: '', weight: 0.6 },
        { id: 'c', source: 's4', target: 's5', kind: 'edge', relation: 'ABOUT', weight: 0.6 },
      ],
      stats: { nodes: 5, links: 3, by_namespace: { self: 5 }, by_type: { lesson: 1, opinion: 1, interest: 1, self_trait: 1, value: 1 }, truncated: false },
    }));
    renderPage();
    const legend = await screen.findByLabelText('Legend');
    ['Lesson', 'Opinion', 'Interest', 'Self trait', 'Value'].forEach((t) => expect(within(legend).getByText(t)).toBeInTheDocument());
    expect(await screen.findByTestId('graph')).toHaveTextContent('5 nodes 3 links');
  });

  test('shows the canvas with an aria-label, and the list view toggle swaps it', async () => {
    renderPage();
    const canvas = await screen.findByTestId('graph');
    expect(canvas).toHaveAttribute('aria-label', expect.stringContaining('4 things Sparky knows'));
    expect(canvas).toHaveTextContent('4 nodes 2 links');
    fireEvent.click(screen.getByRole('button', { name: 'List view' }));
    expect(screen.queryByTestId('graph')).toBeNull();
    expect(screen.getByRole('region', { name: 'Knowledge, 1 items' })).toBeInTheDocument();
    expect(JSON.parse(window.localStorage.getItem(FILTERS_KEY)).listView).toBe(true);
  });

  test('the similarity toggle drops similar links and the choice persists', async () => {
    renderPage();
    await screen.findByTestId('graph');
    fireEvent.click(screen.getByRole('checkbox', { name: 'Show similarity links' }));
    expect(screen.getByTestId('graph')).toHaveTextContent('4 nodes 1 links');
    expect(JSON.parse(window.localStorage.getItem(FILTERS_KEY)).showSimilar).toBe(false);
  });

  test('namespace and type chips filter the data and show counts', async () => {
    renderPage();
    await screen.findByTestId('graph');
    fireEvent.click(screen.getByRole('button', { name: 'About you 2' }));
    expect(screen.getByTestId('graph')).toHaveTextContent('2 nodes');
    fireEvent.click(screen.getByRole('button', { name: 'Lesson 1' }));
    expect(screen.getByTestId('graph')).toHaveTextContent('1 nodes');
    expect(screen.getByRole('button', { name: 'About you 2' })).toHaveAttribute('aria-pressed', 'false');
  });

  test('with every group off it shows a message and does not call the API again', async () => {
    renderPage();
    await screen.findByTestId('graph');
    ['Knowledge 1', 'About you 2', 'About Sparky 1'].forEach((n) => fireEvent.click(screen.getByRole('button', { name: n })));
    expect(screen.getByText(/Everything is filtered out/)).toBeInTheDocument();
    expect(api.fetchBrainGraph).toHaveBeenCalledTimes(1);
  });

  test('saved filters are applied on load', async () => {
    window.localStorage.setItem(FILTERS_KEY, JSON.stringify({ namespaces: { domain: true, persona: false, self: true }, hiddenTypes: [], showSimilar: true }));
    renderPage();
    expect(await screen.findByTestId('graph')).toHaveTextContent('2 nodes');
  });

  test('works when localStorage throws', async () => {
    jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    renderPage();
    expect(await screen.findByTestId('graph')).toHaveTextContent('4 nodes');
    fireEvent.click(screen.getByRole('button', { name: 'About you 2' }));
    expect(screen.getByTestId('graph')).toHaveTextContent('2 nodes');
    jest.restoreAllMocks();
  });

  test('search shows a match count; Enter flies to the best match and opens its details', async () => {
    renderPage();
    await screen.findByTestId('graph');
    const box = screen.getByRole('searchbox', { name: 'Search what Sparky knows' });
    fireEvent.change(box, { target: { value: 'tea' } });
    expect(screen.getByText('1 match')).toBeInTheDocument();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(mockFlyTo).toHaveBeenCalledWith('n2');
    await waitFor(() => expect(api.fetchBrainNode).toHaveBeenCalledWith('n2', false, false));
    fireEvent.change(box, { target: { value: 'nothing-like-this' } });
    expect(screen.getByText('0 matches')).toBeInTheDocument();
  });

  test('Reset view asks the graph to fit', async () => {
    renderPage();
    await screen.findByTestId('graph');
    fireEvent.click(screen.getByRole('button', { name: 'Reset view' }));
    expect(mockReset).toHaveBeenCalled();
  });
});

describe('list view filtering', () => {
  test('search filters the list as you type', async () => {
    renderPage();
    await screen.findByText('Python');
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search what Sparky knows' }), { target: { value: 'green' } });
    expect(screen.getByText('Likes tea')).toBeInTheDocument();
    expect(screen.queryByText('Python')).toBeNull();
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search what Sparky knows' }), { target: { value: 'zzz' } });
    expect(screen.getByText('Nothing matches.')).toBeInTheDocument();
  });

  test('a namespace chip filters the list', async () => {
    renderPage();
    await screen.findByText('Python');
    fireEvent.click(screen.getByRole('button', { name: 'Knowledge 1' }));
    expect(screen.queryByText('Python')).toBeNull();
    expect(screen.getByText('Likes tea')).toBeInTheDocument();
  });
});

describe('detail panel', () => {
  const open = async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Python/ }));
    return screen.findByRole('complementary', { name: 'Details' });
  };

  test('shows label, chips, full summary, evidence, date, sources and neighbours', async () => {
    const panel = await open();
    expect(await within(panel).findByRole('heading', { name: 'Python' })).toBeInTheDocument();
    expect(within(panel).getByText('Knowledge')).toBeInTheDocument();
    expect(within(panel).getByText('Concept')).toBeInTheDocument();
    expect(within(panel).getByText('A programming language')).toBeInTheDocument();
    expect(within(panel).getByText(/Seen 2 times/)).toBeInTheDocument();
    const link = within(panel).getByRole('link', { name: 'Python docs' });
    expect(link).toHaveAttribute('href', 'https://example.com/py');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(link).toHaveAttribute('target', '_blank');
    expect(within(panel).getByRole('button', { name: /Likes tea/ })).toBeInTheDocument();
  });

  test('only http and https sources are links; untrusted text is not rendered as HTML', async () => {
    api.fetchBrainNode.mockResolvedValue(
      detail({}, {
        summary: '<img src=x onerror="alert(1)"> <b>bold</b>',
        sources: [{ url: `${'javascript'}:alert(1)`, title: 'Evil' }, { url: 'https://ok.example/', title: 'Fine' }],
      })
    );
    const panel = await open();
    expect(await within(panel).findByText('<img src=x onerror="alert(1)"> <b>bold</b>')).toBeInTheDocument();
    expect(within(panel).queryByRole('img')).toBeNull();
    expect(within(panel).queryByRole('link', { name: 'Evil' })).toBeNull();
    expect(within(panel).getByText('Evil')).toBeInTheDocument();
    expect(within(panel).getByRole('link', { name: 'Fine' })).toBeInTheDocument();
  });

  test('clicking a neighbour selects it', async () => {
    const panel = await open();
    fireEvent.click(await within(panel).findByRole('button', { name: /Likes tea/ }));
    await waitFor(() => expect(api.fetchBrainNode).toHaveBeenCalledWith('n2', false, false));
  });

  test('Forget is hidden when the node cannot be forgotten', async () => {
    api.fetchBrainNode.mockResolvedValue(detail({ can_forget: false }));
    const panel = await open();
    await within(panel).findByText('A programming language');
    expect(within(panel).queryByRole('button', { name: 'Forget' })).toBeNull();
  });

  test('Forget asks for confirmation, deletes, closes the panel and refetches the map', async () => {
    api.deleteBrainNode.mockResolvedValue(null);
    const panel = await open();
    fireEvent.click(await within(panel).findByRole('button', { name: 'Forget' }));
    const dialog = await screen.findByRole('dialog');
    expect(api.deleteBrainNode).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Forget' }));
    await waitFor(() => expect(api.deleteBrainNode).toHaveBeenCalledWith('n1'));
    await waitFor(() => expect(screen.queryByRole('complementary', { name: 'Details' })).toBeNull());
    await waitFor(() => expect(api.fetchBrainGraph).toHaveBeenCalledTimes(2));
  });

  test('cancelling the confirm deletes nothing', async () => {
    const panel = await open();
    fireEvent.click(await within(panel).findByRole('button', { name: 'Forget' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(api.deleteBrainNode).not.toHaveBeenCalled();
  });

  test('a failed forget shows the error and keeps the panel', async () => {
    api.deleteBrainNode.mockRejectedValue(Object.assign(new Error('nope'), { detail: 'Not allowed' }));
    const panel = await open();
    fireEvent.click(await within(panel).findByRole('button', { name: 'Forget' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Forget' }));
    expect(await within(panel).findByText('Not allowed')).toBeInTheDocument();
  });

  test('a 404 says it is no longer there', async () => {
    api.fetchBrainNode.mockRejectedValue(Object.assign(new Error('Not found'), { status: 404 }));
    const panel = await open();
    expect(await within(panel).findByText(/no longer in Sparky/)).toBeInTheDocument();
  });

  test('Esc and the close button clear the selection', async () => {
    await open();
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('complementary', { name: 'Details' })).toBeNull());
    fireEvent.click(screen.getByRole('button', { name: /Python/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Close details' }));
    expect(screen.queryByRole('complementary', { name: 'Details' })).toBeNull();
  });
});

describe('entity detail panel', () => {
  const note = (id, label, relevance, over = {}) => ({
    id, label, namespace: 'domain', type: 'fact', kind: 'edge', relation: 'ABOUT', direction: 'in', weight: 0.5, relevance, ...over,
  });
  const entityDetail = () =>
    detail(
      {
        neighbors: [
          note('a', 'Priya reviews migrations', 0.34),
          note('b', 'Priya Raman: Prefers tabs', 0.25, { namespace: 'persona' }),
          note('c', 'Weak note', 0.1),
        ],
      },
      { type: 'entity', kind: 'person', label: 'Priya Raman', summary: '', aliases: ['Priya'], sources: [] }
    );
  const open = async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Python/ }));
    return screen.findByRole('complementary', { name: 'Details' });
  };

  test('shows kind, aliases and everything known about it, strongest first', async () => {
    api.fetchBrainNode.mockResolvedValue(entityDetail());
    const panel = await open();
    expect(await within(panel).findByText('Entity: person')).toBeInTheDocument();
    expect(within(panel).getByText('Also called Priya')).toBeInTheDocument();
    const section = within(panel).getByRole('region', { name: 'Everything known about Priya Raman' });
    const names = within(section).getAllByRole('button').map((b) => b.textContent);
    expect(names[0]).toMatch(/Priya reviews migrations/);
    expect(names.some((n) => /Weak note/.test(n))).toBe(true);
  });

  test('the strength slider also filters the detail list and says how many are hidden', async () => {
    api.fetchBrainNode.mockResolvedValue(entityDetail());
    const panel = await open();
    await within(panel).findByText('Also called Priya');
    fireEvent.change(screen.getByRole('slider'), { target: { value: 0.3 } });
    await waitFor(() => expect(within(panel).queryByText(/Weak note/)).toBeNull());
    expect(within(panel).queryByText(/Prefers tabs/)).toBeNull();
    expect(within(panel).getByText(/Priya reviews migrations/)).toBeInTheDocument();
    expect(within(panel).getByText(/2 weaker connections are hidden/)).toBeInTheDocument();
  });

  test('forgetting an entity says that the notes stay', async () => {
    api.fetchBrainNode.mockResolvedValue(entityDetail());
    const panel = await open();
    fireEvent.click(await within(panel).findByRole('button', { name: 'Forget' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/The notes themselves stay/)).toBeInTheDocument();
  });
});

describe('documents', () => {
  const docNode = node('d1', { namespace: 'domain', type: 'document', label: 'plan.pdf', summary: '6 passages · Artifacts' });
  const withDocs = () =>
    graph({ nodes: [...graph().nodes, docNode], stats: { nodes: 5, links: 2, by_type: {}, truncated: false } });
  const docDetail = (document = {}) => ({
    node: { ...docNode, evidence: 0 },
    neighbors: [],
    can_forget: false,
    document: {
      id: 'doc-1', filename: 'plan.pdf', passages: 6, chars: 12345, collection_id: 'c1', collection_name: 'Artifacts',
      source: 'generated', reviewed: false, kept: false, chat_id: null, uploaded_at: '2026-02-03T00:00:00Z', ext: 'pdf', ...document,
    },
  });

  test('the switch fetches with include_documents, persists, and shows documents in the list', async () => {
    api.fetchBrainGraph.mockImplementation(async (p) => (p.include_documents ? withDocs() : graph()));
    renderPage();
    await screen.findByText('Python');
    expect(api.fetchBrainGraph).toHaveBeenLastCalledWith(expect.objectContaining({ include_documents: false }));
    expect(screen.queryByText('plan.pdf')).toBeNull();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Show documents' }));
    expect(await screen.findByText('plan.pdf')).toBeInTheDocument();
    expect(api.fetchBrainGraph).toHaveBeenLastCalledWith(expect.objectContaining({ include_documents: true }));
    expect(window.localStorage.getItem(DOCUMENTS_KEY)).toBe('true');
    expect(screen.getByRole('button', { name: 'Document 1' })).toBeInTheDocument();
  });

  test('the saved choice is applied on load', async () => {
    window.localStorage.setItem(DOCUMENTS_KEY, 'true');
    api.fetchBrainGraph.mockResolvedValue(withDocs());
    renderPage();
    expect(await screen.findByText('plan.pdf')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Show documents' })).toBeChecked();
    expect(api.fetchBrainGraph).toHaveBeenCalledWith(expect.objectContaining({ include_documents: true }));
  });

  test('a document node shows its meta, a note and an Open document link', async () => {
    window.localStorage.setItem(DOCUMENTS_KEY, 'true');
    api.fetchBrainGraph.mockResolvedValue(withDocs());
    api.fetchBrainNode.mockResolvedValue(docDetail());
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /plan\.pdf/ }));
    const panel = await screen.findByRole('complementary', { name: 'Details' });
    expect(await within(panel).findByRole('heading', { name: 'plan.pdf' })).toBeInTheDocument();
    expect(api.fetchBrainNode).toHaveBeenCalledWith('d1', false, true);
    expect(within(panel).getAllByText('Document').length).toBeGreaterThan(0);
    expect(within(panel).getByText('Size')).toBeInTheDocument();
    expect(within(panel).getByText('6 passages · 12,345 characters')).toBeInTheDocument();
    expect(within(panel).getByText('Collection')).toBeInTheDocument();
    expect(within(panel).getByText('Artifacts')).toBeInTheDocument();
    expect(within(panel).getByText('Written by Sparky · Unreviewed')).toBeInTheDocument();
    expect(within(panel).getByText(/only through document search/)).toBeInTheDocument();
    expect(within(panel).getByRole('link', { name: 'Open document' })).toHaveAttribute('href', '/documents/doc-1');
    expect(within(panel).queryByRole('button', { name: 'Forget' })).toBeNull();
  });
});

describe('layout controls', () => {
  beforeEach(() => isWebGLAvailable.mockReturnValue(true));

  test('the view button reads Map view in list view and List view in the map', async () => {
    renderPage();
    await screen.findByTestId('graph');
    expect(screen.getByRole('button', { name: 'List view' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('button', { name: 'Reset view' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'List view' }));
    const back = screen.getByRole('button', { name: 'Map view' });
    expect(back).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByRole('button', { name: 'Reset view' })).toBeNull();
    expect(screen.getByRole('checkbox', { name: 'Show similarity links' })).toBeDisabled();
    fireEvent.click(back);
    expect(await screen.findByTestId('graph')).toBeInTheDocument();
  });

  test('the legend is a button that opens and closes the panel, and remembers it', async () => {
    window.localStorage.setItem(LEGEND_KEY, 'false');
    renderPage();
    await screen.findByTestId('graph');
    const button = screen.getByRole('button', { name: 'Legend' });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('complementary', { name: 'Legend' })).toBeNull();
    fireEvent.click(button);
    expect(screen.getByRole('complementary', { name: 'Legend' })).toBeInTheDocument();
    expect(window.localStorage.getItem(LEGEND_KEY)).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Legend' }));
    expect(screen.queryByRole('complementary', { name: 'Legend' })).toBeNull();
    expect(window.localStorage.getItem(LEGEND_KEY)).toBe('false');
  });

  test('the Live badge sits in the controls, not over the map', async () => {
    renderPage();
    await screen.findByTestId('graph');
    expect(screen.getByText('Live')).toBeInTheDocument();
  });
});
