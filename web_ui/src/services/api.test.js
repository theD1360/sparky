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
