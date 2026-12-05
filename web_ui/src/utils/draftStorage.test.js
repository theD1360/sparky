import { readDraft, writeDraft, clearDraft, isStale, DRAFT_STORAGE_KEY, DRAFT_STALE_MS } from './draftStorage';

const memoryStorage = () => {
  const data = {};
  return {
    getItem: (k) => (k in data ? data[k] : null),
    setItem: (k, v) => {
      data[k] = String(v);
    },
    removeItem: (k) => {
      delete data[k];
    },
  };
};

describe('draftStorage', () => {
  it('round-trips the draft with its timestamp', () => {
    const s = memoryStorage();
    writeDraft('c1', 1234, s);
    expect(readDraft(s)).toEqual({ chatId: 'c1', touchedAt: 1234 });
  });

  it('treats a plain id from an older build as stale', () => {
    const s = memoryStorage();
    s.setItem(DRAFT_STORAGE_KEY, 'c1');
    const draft = readDraft(s);
    expect(draft).toEqual({ chatId: 'c1', touchedAt: 0 });
    expect(isStale(draft, 1000000)).toBe(true);
  });

  it('ignores garbage', () => {
    const s = memoryStorage();
    s.setItem(DRAFT_STORAGE_KEY, '{nope');
    expect(readDraft(s)).toBeNull();
  });

  it('is stale only after the threshold', () => {
    const now = 1000000;
    expect(isStale({ chatId: 'c', touchedAt: now - DRAFT_STALE_MS + 1 }, now)).toBe(false);
    expect(isStale({ chatId: 'c', touchedAt: now - DRAFT_STALE_MS - 1 }, now)).toBe(true);
    expect(isStale(null, now)).toBe(false);
  });

  it('clears only the matching chat when asked to', () => {
    const s = memoryStorage();
    writeDraft('c1', 1, s);
    clearDraft('other', s);
    expect(readDraft(s)).not.toBeNull();
    clearDraft('c1', s);
    expect(readDraft(s)).toBeNull();
  });

  it('survives storage that throws', () => {
    const broken = {
      getItem: () => {
        throw new Error('x');
      },
      setItem: () => {
        throw new Error('x');
      },
      removeItem: () => {
        throw new Error('x');
      },
    };
    expect(readDraft(broken)).toBeNull();
    expect(() => writeDraft('c', 1, broken)).not.toThrow();
    expect(() => clearDraft(null, broken)).not.toThrow();
  });
});
