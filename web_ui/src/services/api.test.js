import { errorMessage } from './api';

describe('errorMessage', () => {
  test('uses a string detail', () => {
    expect(errorMessage({ detail: 'Nope' }, 'fb')).toBe('Nope');
  });

  test('joins the msg of a pydantic list detail', () => {
    const body = { detail: [{ loc: ['body', 'name'], msg: 'Field required', type: 'missing' }, { loc: ['body', 'x'], msg: 'Bad value' }] };
    expect(errorMessage(body, 'fb')).toBe('Field required; Bad value');
  });

  test('falls back for an empty list or unknown body', () => {
    expect(errorMessage({ detail: [] }, 'fb')).toBe('fb');
    expect(errorMessage(null, 'fb')).toBe('fb');
  });
});

describe('uploadDocument', () => {
  const { uploadDocument } = require('./api');
  afterEach(() => {
    delete global.fetch;
  });

  test('posts multipart without a JSON content type', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, text: async () => '{"id":"d","status":"created","chunks":2}' });
    const result = await uploadDocument(new File(['x'], 'a.txt'));
    expect(result.status).toBe('created');
    const [url, init] = global.fetch.mock.calls[0];
    expect(url).toMatch(/\/api\/documents$/);
    expect(init.method).toBe('POST');
    expect(init.body).toBeInstanceOf(FormData);
    expect(init.headers['Content-Type']).toBeUndefined();
  });

  test('rejects with the server detail', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: false, status: 415, text: async () => '{"detail":"Unsupported file type"}' });
    await expect(uploadDocument(new File(['x'], 'a.exe'))).rejects.toMatchObject({ status: 415, detail: 'Unsupported file type' });
  });
});

describe('document collections api', () => {
  const api = require('./api');
  afterEach(() => {
    delete global.fetch;
  });
  const ok = (body) => jest.fn().mockResolvedValue({ ok: true, text: async () => JSON.stringify(body), blob: async () => 'BLOB' });

  test('upload sends collection_id only when given', async () => {
    global.fetch = ok({});
    await api.uploadDocument(new File(['x'], 'a.txt'), 'c1');
    expect(global.fetch.mock.calls[0][1].body.get('collection_id')).toBe('c1');
    await api.uploadDocument(new File(['x'], 'a.txt'));
    expect(global.fetch.mock.calls[1][1].body.has('collection_id')).toBe(false);
  });

  test('fetchDocument gets one document by id', async () => {
    global.fetch = ok({ id: 'd 1', passages: [] });
    expect(await api.fetchDocument('d 1')).toEqual({ id: 'd 1', passages: [] });
    expect(global.fetch.mock.calls[0][0]).toMatch(/\/api\/documents\/d%201$/);
  });

  test('search scopes by collection and move patches collection_id', async () => {
    global.fetch = ok([]);
    await api.searchDocuments('q', { collectionId: 'unsorted' });
    expect(global.fetch.mock.calls[0][0]).toMatch(/collection_id=unsorted/);
    await api.moveDocument('d1', null);
    expect(global.fetch.mock.calls[1][1]).toMatchObject({ method: 'PATCH', body: '{"collection_id":null}' });
  });

  test('the file download is fetched with the bearer header and returns a blob', async () => {
    localStorage.setItem('access_token', 'tok');
    global.fetch = ok({});
    expect(await api.fetchDocumentFile('d1')).toBe('BLOB');
    expect(global.fetch.mock.calls[0][1].headers.Authorization).toBe('Bearer tok');
    localStorage.removeItem('access_token');
  });
});

describe('chat attachment api', () => {
  const api = require('./api');
  afterEach(() => {
    delete global.fetch;
  });

  test('uploads to the chat attachments endpoint and surfaces detail on failure', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, text: async () => '{"id":"d1","kind":"image","description":"x"}' });
    const r = await api.uploadChatAttachment('chat 1', new File(['x'], 'a.png'));
    expect(r.id).toBe('d1');
    expect(global.fetch.mock.calls[0][0]).toMatch(/\/api\/chats\/chat%201\/attachments$/);
    expect(global.fetch.mock.calls[0][1].body).toBeInstanceOf(FormData);
    global.fetch = jest.fn().mockResolvedValue({ ok: false, status: 415, text: async () => '{"detail":"Unsupported file type"}' });
    await expect(api.uploadChatAttachment('c', new File(['x'], 'a.png'))).rejects.toMatchObject({ status: 415, detail: 'Unsupported file type' });
  });

  test('keep omits collection_id unless given', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, text: async () => '{}' });
    await api.keepDocument('d1', true);
    expect(global.fetch.mock.calls[0][1].body).toBe('{"kept":true}');
    await api.keepDocument('d1', true, null);
    expect(global.fetch.mock.calls[1][1].body).toBe('{"kept":true,"collection_id":null}');
  });

  test('thumbnail is fetched with the bearer header', async () => {
    localStorage.setItem('access_token', 'tok');
    global.fetch = jest.fn().mockResolvedValue({ ok: true, blob: async () => 'BLOB' });
    expect(await api.fetchFileThumbnail('file:abc')).toBe('BLOB');
    expect(global.fetch.mock.calls[0][0]).toMatch(/\/file_thumbnail\/file:abc$/);
    expect(global.fetch.mock.calls[0][1].headers.Authorization).toBe('Bearer tok');
    localStorage.removeItem('access_token');
  });
});

describe('user MCP api', () => {
  const api = require('./api');
  afterEach(() => {
    delete global.fetch;
  });

  test('testUserMcpServer posts the definition', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, text: async () => '{"ok":true,"tools":[],"error":null}' });
    const result = await api.testUserMcpServer('u 1', { url: 'https://x/mcp', transport: 'sse', server_name: 'a' });
    expect(result.ok).toBe(true);
    const [url, init] = global.fetch.mock.calls[0];
    expect(url).toMatch(/\/api\/user\/u%201\/mcp\/test$/);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toEqual({ url: 'https://x/mcp', transport: 'sse', server_name: 'a' });
  });

  test('testUserMcpServer surfaces a 422 detail', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: false, status: 422, text: async () => '{"detail":"Invalid URL"}' });
    await expect(api.testUserMcpServer('u1', { url: 'x' })).rejects.toMatchObject({ status: 422, detail: 'Invalid URL' });
  });

  test('updateUserMcpServer sends an empty bearerToken to remove it', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, text: async () => '{}' });
    await api.updateUserMcpServer('u1', 'a b', { url: 'https://x', bearerToken: '' });
    const [url, init] = global.fetch.mock.calls[0];
    expect(url).toMatch(/\/mcp\/servers\/a%20b$/);
    expect(init.method).toBe('PUT');
    expect(JSON.parse(init.body).bearerToken).toBe('');
  });
});

describe('brain api documents flag', () => {
  const { fetchBrainGraph, fetchBrainNode } = require('./api');
  afterEach(() => {
    delete global.fetch;
  });
  const ok = () => jest.fn().mockResolvedValue({ ok: true, text: async () => '{}' });

  test('the graph and node requests carry include_documents', async () => {
    global.fetch = ok();
    await fetchBrainGraph({ include_documents: true });
    await fetchBrainGraph();
    await fetchBrainNode('n1', false, true);
    const urls = global.fetch.mock.calls.map((c) => c[0]);
    expect(urls[0]).toMatch(/include_documents=true/);
    expect(urls[1]).toMatch(/include_documents=false/);
    expect(urls[2]).toMatch(/include_episodes=false&include_documents=true/);
  });
});
