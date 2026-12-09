// HTML escaping for text that is inserted with innerHTML.
// Every value that comes from the database, the server or the user must go through
// escapeHtml() before it is placed in an HTML string, so that "<", ">", "&" and quotes
// show as text and can never become markup or script.

export function escapeHtml(value) {
  if (value === null || value === undefined) return '';
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}
