import { computed, onScopeDispose, reactive, ref, watch } from 'vue';
import { api } from '../api.js';
import { useToast } from './useToast.js';

/**
 * Owns the plugin list, its filters and its sort order.
 *
 * Filtering is the server's job and only the server's job -- the previous
 * implementation sent the filters to /api/plugins and then re-applied them to
 * the response, so the two could disagree. Here the client only sorts.
 */
export function usePlugins() {
  const toast = useToast();

  const filters = reactive({
    minInstalls: 50000,
    search: '',
    testedOnly: false,
    vdp: 'all',
    findings: 'all',
  });

  const plugins = ref([]);
  const stats = ref({});
  const loading = ref(false);
  const loaded = ref(false);

  const sortKey = ref('active_installs');
  const sortDir = ref('desc');

  let searchTimer = null;
  let statsTimer = null;
  let requestSeq = 0;

  async function load() {
    const seq = ++requestSeq;
    loading.value = true;
    try {
      const rows = await api.plugins(filters);
      // A slower earlier request must not overwrite a newer response.
      if (seq !== requestSeq) return;
      plugins.value = rows;
      loaded.value = true;
    } catch (err) {
      if (seq === requestSeq) toast.error(err.message);
    } finally {
      if (seq === requestSeq) loading.value = false;
    }
  }

  async function loadStats() {
    try {
      stats.value = await api.stats();
    } catch {
      // Stats are ambient; a blip here should not raise a toast every 15s.
    }
  }

  /** Merge fresh rows into the existing array, preserving object identity so
   *  Vue patches only the cells that actually changed. */
  function merge(rows) {
    const byslug = new Map(plugins.value.map((p) => [p.slug, p]));
    let changed = rows.length !== plugins.value.length;
    for (const row of rows) {
      const existing = byslug.get(row.slug);
      if (!existing) { changed = true; continue; }
      for (const key of Object.keys(row)) {
        if (key === 'findings') continue;
        if (existing[key] !== row[key]) { existing[key] = row[key]; changed = true; }
      }
    }
    if (changed && rows.length !== plugins.value.length) plugins.value = rows;
  }

  async function refreshInPlace() {
    try {
      merge(await api.plugins(filters));
    } catch {
      // Background refresh; failure is not worth interrupting the user.
    }
  }

  const sorted = computed(() => {
    const key = sortKey.value;
    const dir = sortDir.value === 'asc' ? 1 : -1;
    return [...plugins.value].sort((a, b) => {
      let av = a[key];
      let bv = b[key];
      if (key === 'findings') { av = a.findings?.total || 0; bv = b.findings?.total || 0; }
      if (key === 'risk') {
        av = (a.findings?.risk || 0) * 100000 + (a.findings?.total || 0);
        bv = (b.findings?.risk || 0) * 100000 + (b.findings?.total || 0);
      }
      if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir;
      if (typeof av === 'boolean') return (Number(av) - Number(bv)) * dir;
      return String(av ?? '').localeCompare(String(bv ?? ''), undefined, { sensitivity: 'base' }) * dir;
    });
  });

  function sortBy(key) {
    if (sortKey.value === key) {
      sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc';
    } else {
      sortKey.value = key;
      // Numbers read best largest-first; text reads best A-Z.
      sortDir.value = ['active_installs', 'findings', 'risk'].includes(key) ? 'desc' : 'asc';
    }
  }

  async function setTested(plugin, tested) {
    const previous = plugin.tested;
    plugin.tested = tested;             // optimistic
    try {
      await api.setTested(plugin.slug, tested);
      loadStats();
    } catch (err) {
      plugin.tested = previous;         // roll back on failure
      toast.error(`Could not save: ${err.message}`);
    }
  }

  /** Re-run the wordpress.org scraper, then pick up whatever it added. */
  async function refetchCatalogFromApi() {
    try {
      await api.refetchCatalog(filters.minInstalls);
      toast.info('Fetching the plugin catalog from wordpress.org — this takes a few minutes');
      // The scrape runs in a background thread server-side; give it a moment
      // then reload. Re-running Fetch later picks up anything still in flight.
      setTimeout(() => { load(); loadStats(); }, 5000);
    } catch (err) {
      toast.error(`Fetch failed: ${err.message}`);
    }
  }

  async function download(plugin) {
    try {
      const res = await api.download(plugin.slug);
      plugin.downloaded = true;
      toast.success(`${plugin.name} saved to ${res.path || 'wp-labs/zips'}`);
    } catch (err) {
      toast.error(`Download failed: ${err.message}`);
    }
  }

  // Typing should not fire a request per keystroke.
  watch(() => filters.search, () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(load, 250);
  });

  watch(
    () => [filters.minInstalls, filters.testedOnly, filters.vdp, filters.findings],
    load,
  );

  statsTimer = setInterval(loadStats, 15000);

  // Every timer this composable starts is cleared when its scope goes away.
  onScopeDispose(() => {
    clearTimeout(searchTimer);
    clearInterval(statsTimer);
    requestSeq++;              // invalidate any in-flight response
  });

  load();
  loadStats();

  return {
    filters, plugins, sorted, stats, loading, loaded,
    sortKey, sortDir, sortBy,
    load, loadStats, refreshInPlace, setTested, download, refetchCatalogFromApi,
  };
}
