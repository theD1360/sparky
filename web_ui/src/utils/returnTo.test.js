import { pathOf, returnPathFrom } from './returnTo';

describe('returnTo', () => {
  test('pathOf keeps the query string and hash', () => {
    expect(pathOf({ pathname: '/oauth/consent', search: '?req=abc', hash: '#x' })).toBe('/oauth/consent?req=abc#x');
    expect(pathOf(null)).toBe('/');
  });

  test('returnPathFrom reads a location or a string', () => {
    expect(returnPathFrom({ from: { pathname: '/oauth/consent', search: '?req=abc' } })).toBe('/oauth/consent?req=abc');
    expect(returnPathFrom({ from: '/chat/1' })).toBe('/chat/1');
  });

  test('falls back for missing, external or loop-back targets', () => {
    expect(returnPathFrom(null)).toBe('/');
    expect(returnPathFrom({})).toBe('/');
    expect(returnPathFrom({ from: 'https://evil.example' })).toBe('/');
    expect(returnPathFrom({ from: '//evil.example' })).toBe('/');
    expect(returnPathFrom({ from: { pathname: '/login' } })).toBe('/');
    expect(returnPathFrom({ from: { pathname: '/register' } }, '/chat')).toBe('/chat');
  });
});
