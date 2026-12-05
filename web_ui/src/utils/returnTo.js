/**
 * Where to go after signing in. ProtectedRoute puts the page the visitor wanted (path, query string and
 * hash) into the router state when it sends them to /login; Login reads it back with `returnPathFrom`.
 */

/** "/path?query#hash" of a router location. */
export function pathOf(location) {
  if (!location) return '/';
  return `${location.pathname || '/'}${location.search || ''}${location.hash || ''}`;
}

/**
 * The path to return to from a router state, or `fallback`. Only same-origin app paths are accepted
 * (a leading single slash), so a crafted state can never send the user to another site.
 */
export function returnPathFrom(state, fallback = '/') {
  const from = state && state.from;
  const path = typeof from === 'string' ? from : from && typeof from === 'object' ? pathOf(from) : null;
  if (!path || !path.startsWith('/') || path.startsWith('//') || path.startsWith('/\\')) return fallback;
  if (path === '/login' || path.startsWith('/login?') || path.startsWith('/register')) return fallback;
  return path;
}
