/** Presentation helpers shared across components. */

export function formatInstalls(n) {
  if (!n) return '0';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n % 1_000_000 === 0 ? 0 : 1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(n % 1_000 === 0 ? 0 : 1)}K`;
  return String(n);
}

export function formatDateTime(iso) {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleString(undefined, {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
  });
}

export function formatRelative(iso) {
  if (!iso) return 'never';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 'never';
  const mins = Math.round((Date.now() - d.getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

/** Short display label for a finding category. */
export const CATEGORY_LABEL = {
  rce: 'RCE',
  sqli: 'SQLi',
  lfi: 'LFI',
  deserial: 'Deser',
  'file-write': 'Write',
  ssrf: 'SSRF',
  xss: 'XSS',
  redirect: 'Redir',
  nonce: 'Nonce',
  auth: 'Auth',
};

/** Worst-first, matching the backend's CATEGORY_RANK. */
export const CATEGORY_ORDER = [
  'rce', 'sqli', 'lfi', 'deserial', 'file-write',
  'ssrf', 'xss', 'redirect', 'nonce', 'auth',
];

export function sortedCategories(categories) {
  return CATEGORY_ORDER
    .filter((c) => categories?.[c])
    .map((c) => ({ key: c, label: CATEGORY_LABEL[c] || c, count: categories[c] }));
}

export const patchstackUrl = (slug) =>
  `https://patchstack.com/database/wordpress/plugin/${encodeURIComponent(slug)}/vulnerabilities`;
