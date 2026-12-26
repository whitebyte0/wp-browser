import { ref } from 'vue';
import { api } from '../api.js';

/** PoC suites under wp-labs/pocs: markdown reports + triage statuses. */
export function usePocs() {
  const plugins = ref([]);
  const root = ref('');
  const current = ref(null);   // { slug, name, html, status }
  const loading = ref(true);
  const reportLoading = ref(false);

  async function load() {
    loading.value = true;
    try {
      const data = await api.pocsList();
      plugins.value = data.plugins || [];
      root.value = data.root || '';
      const first = plugins.value[0];
      if (first) await open(first.slug, first.reports[0].name);
    } catch {
      plugins.value = [];
    } finally {
      loading.value = false;
    }
  }

  async function open(slug, name) {
    reportLoading.value = true;
    current.value = { slug, name, html: '', status: _statusOf(slug, name) };
    try {
      current.value = await api.pocReport(slug, name);
    } catch {
      current.value = null;
    } finally {
      reportLoading.value = false;
    }
  }

  function _statusOf(slug, name) {
    for (const g of plugins.value) {
      if (g.slug !== slug) continue;
      return g.reports.find((r) => r.name === name)?.status || '';
    }
    return '';
  }

  /** Set or clear (status='') the triage status; sidebar stays in sync. */
  async function setStatus(slug, name, status) {
    await api.pocSetStatus(slug, name, status);
    for (const g of plugins.value) {
      if (g.slug !== slug) continue;
      const r = g.reports.find((x) => x.name === name);
      if (r) r.status = status;
    }
    if (current.value?.slug === slug && current.value?.name === name) {
      current.value.status = status;
    }
  }

  load();

  return { plugins, root, current, loading, reportLoading, load, open, setStatus };
}
