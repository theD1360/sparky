import { provisionalTitle } from './chatTitle';

describe('provisionalTitle', () => {
  test('uses the first line of the message', () => {
    expect(provisionalTitle('Plan my trip\nto Lisbon')).toBe('Plan my trip');
  });
  test('strips the /research prefix', () => {
    expect(provisionalTitle('/research solar panels')).toBe('solar panels');
  });
  test('falls back for empty and attachment-only messages', () => {
    expect(provisionalTitle('')).toBe('New chat');
    expect(provisionalTitle('[Attached 1 file: report.pdf]')).toBe('New chat');
  });
});
