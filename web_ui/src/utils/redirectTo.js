/** Leave the app for an external URL (the OAuth client's redirect). Its own module so tests can replace it. */
export function redirectTo(url) {
  window.location.assign(url);
}
