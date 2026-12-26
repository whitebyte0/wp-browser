/**
 * The only module that calls fetch(). Everything above it works with plain
 * objects and never sees a URL, a query string, or a status code.
 *
 * This is also the type boundary: SQLite stores tested/downloaded as 0/1
 * integers, while the UI wants booleans. Conversion happens here so no
 * component ever writes a boolean into an INTEGER column.
 */

async function request(url, options = {}) {
  let response;
  try {
    response = await fetch(url, options);
  } catch (cause) {
    throw new Error('Cannot reach the server', { cause });
  }

  let payload = null;
  try {
    payload = await response.json();
  } catch {
    // Some endpoints legitimately return an empty body.
  }

  if (!response.ok) {
    throw new Error(payload?.error || `Request failed (${response.status})`);
  }
  return payload;
}

const postJSON = (url, body) =>
  request(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body ?? {}),
  });

/** DB row -> view model. */
function toPlugin(row) {
  return {
    ...row,
    tested: Boolean(row.tested),
    downloaded: Boolean(row.downloaded),
    findings: row.findings || { categories: {}, total: 0, worst: null, risk: 0 },
  };
}

export const api = {
  // --- corpus ---
  async plugins(filters) {
    const params = new URLSearchParams({
      min_installs: filters.minInstalls ?? 0,
      search: filters.search ?? '',
      tested_only: String(Boolean(filters.testedOnly)),
      vdp_filter: filters.vdp ?? 'all',
      findings_filter: filters.findings ?? 'all',
    });
    const rows = await request(`/api/plugins?${params}`);
    return rows.map(toPlugin);
  },

  stats: () => request('/api/stats'),

  setTested: (slug, tested) =>
    postJSON(`/api/plugins/${encodeURIComponent(slug)}/test`, { tested: tested ? 1 : 0 }),

  download: (slug) => postJSON(`/api/plugins/${encodeURIComponent(slug)}/download`),

  refetchCatalog: (minInstalls) =>
    postJSON('/api/plugins/update', { active_installs: Number(minInstalls) }),

  // --- vdp ---
  startVdpCheck: (recheckAll) => postJSON('/api/plugins/check-vdp', { recheck_all: recheckAll }),
  vdpStatus: () => request('/api/plugins/check-vdp-status'),

  // --- findings ---
  findingsSummary: () => request('/api/findings/summary'),
  pluginFindings: (slug) => request(`/api/plugins/${encodeURIComponent(slug)}/findings`),
  startFindingsReindex: () => postJSON('/api/findings/reindex'),
  setFindingVerdict: (payload) => postJSON('/api/findings/verdict', payload),
  findingsReindexStatus: () => request('/api/findings/reindex-status'),
  reportsAvailable: () => request('/api/findings/reports-available'),

  // --- lab ---
  labList: () => request('/lab/api/list'),
  labCorpus: () => request('/lab/api/corpus'),
  labSpawn: (slug, rw) => postJSON('/lab/api/spawn', { slug, rw }),
  labStop: (slug) => postJSON('/lab/api/stop', { slug }),

  // --- scanners ---
  scanStatus: () => request('/api/scan/status'),
  scanStart: (tool, scope, extra = {}) => postJSON('/api/scan/start', { tool, scope, ...extra }),
  scanStop: (mode) => postJSON('/api/scan/stop', { mode }),
  scanDownloadCorpus: () => postJSON('/api/scan/download-corpus'),

  // --- pocs ---
  pocsList: () => request('/api/pocs'),
  pocReport: (slug, name) => request(`/api/pocs/${encodeURIComponent(slug)}/${encodeURIComponent(name)}`),
  pocSetStatus: (slug, name, status) =>
    postJSON(`/api/pocs/${encodeURIComponent(slug)}/${encodeURIComponent(name)}/status`, { status }),
};
