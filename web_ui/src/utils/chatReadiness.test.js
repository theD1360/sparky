import { createChatReadiness, ChatStartError, STATUS_PENDING, STATUS_READY, STATUS_FAILED, STATUS_UNKNOWN } from './chatReadiness';

describe('chat readiness', () => {
  test('ready before wait: wait resolves immediately', async () => {
    const r = createChatReadiness();
    r.begin('c1');
    r.markReady('c1');
    expect(r.status('c1')).toBe(STATUS_READY);
    await expect(r.wait('c1')).resolves.toBe(true);
  });

  test('wait before ready: wait settles when the chat becomes ready', async () => {
    const r = createChatReadiness();
    r.begin('c1');
    let settled = false;
    const p = r.wait('c1').then(() => {
      settled = true;
    });
    await Promise.resolve();
    expect(settled).toBe(false);
    expect(r.status('c1')).toBe(STATUS_PENDING);
    r.markReady('c1');
    await p;
    expect(settled).toBe(true);
  });

  test('start failure rejects current and later waiters with the reason', async () => {
    const r = createChatReadiness();
    r.begin('c1');
    const early = r.wait('c1');
    r.reject('c1', "Couldn't start the chat.", 'failed');
    await expect(early).rejects.toMatchObject({ code: 'failed', message: "Couldn't start the chat." });
    await expect(r.wait('c1')).rejects.toBeInstanceOf(ChatStartError);
    expect(r.status('c1')).toBe(STATUS_FAILED);
  });

  test('cancel rejects waiters as cancelled, and a late ready does not revive the chat', async () => {
    const r = createChatReadiness();
    r.begin('c1');
    const p = r.wait('c1');
    r.reject('c1');
    await expect(p).rejects.toMatchObject({ code: 'cancelled' });
    r.markReady('c1');
    expect(r.status('c1')).toBe(STATUS_FAILED);
  });

  test('two files attached in quick succession wait on the same chat and both proceed once ready', async () => {
    const r = createChatReadiness();
    let startsSent = 0;
    const uploads = [];
    const attach = async (name) => {
      // The first attach creates the chat; the second finds it already pending.
      if (r.status('c1') === STATUS_UNKNOWN) {
        startsSent += 1;
        r.begin('c1');
      }
      await r.wait('c1');
      uploads.push(name);
    };
    const a = attach('a.txt');
    const b = attach('b.txt');
    await Promise.resolve();
    expect(uploads).toEqual([]);
    r.markReady('c1');
    await Promise.all([a, b]);
    expect(startsSent).toBe(1);
    expect(uploads.sort()).toEqual(['a.txt', 'b.txt']);
  });

  test('a chat nobody started here counts as ready; reject on it is a no-op', async () => {
    const r = createChatReadiness();
    await expect(r.wait('existing')).resolves.toBe(true);
    r.reject('existing');
    expect(r.status('existing')).toBe(STATUS_UNKNOWN);
  });

  test('forget rejects pending waiters as cancelled and clears the state', async () => {
    const r = createChatReadiness();
    r.begin('c1');
    const p = r.wait('c1');
    r.forget('c1');
    await expect(p).rejects.toMatchObject({ code: 'cancelled' });
    expect(r.status('c1')).toBe(STATUS_UNKNOWN);
  });

  test('begin on a chat that is already pending keeps its waiters', async () => {
    const r = createChatReadiness();
    r.begin('c1');
    const p = r.wait('c1');
    r.begin('c1');
    r.markReady('c1');
    await expect(p).resolves.toBe(true);
  });
});
