import { computed, onScopeDispose, ref } from 'vue';
import { api } from '../api.js';
import { useToast } from './useToast.js';

const POLL_MS = 1000;

/** Static-analysis index: availability, reindexing, and per-plugin detail. */
export function useFindings(onReindexed) {
  const toast = useToast();

  const available = ref(null);      // null = not yet probed
  const indexedAt = ref(null);
  const running = ref(false);
  const scanned = ref(0);
  const total = ref(0);

  const detail = ref(null);         // { slug, findings, total, truncated }
  const detailLoading = ref(false);

  let timer = null;
  let disposed = false;

  const percent = computed(() =>
    total.value ? Math.round((scanned.value / total.value) * 100) : 0);

  async function probe() {
    try {
      const [reports, summary] = await Promise.all([
        api.reportsAvailable(),
        api.findingsSummary(),
      ]);
      available.value = reports.exists && Object.values(reports.tools).some(Boolean);
      indexedAt.value = summary.indexed_at;
    } catch {
      available.value = false;
    }
  }

  async function poll() {
    if (disposed) return;
    let status;
    try {
      status = await api.findingsReindexStatus();
    } catch {
      timer = setTimeout(poll, POLL_MS);
      return;
    }

    scanned.value = status.scanned || 0;
    total.value = status.total || 0;

    if (status.is_complete) {
      running.value = false;
      clearTimeout(timer);
      timer = null;
      if (status.error) {
        toast.error(`Indexing failed: ${status.error}`);
      } else {
        indexedAt.value = status.indexed_at;
        toast.success(`Indexed findings for ${status.scanned} plugins`);
        await onReindexed?.();
      }
      return;
    }
    timer = setTimeout(poll, POLL_MS);
  }

  async function reindex() {
    if (running.value) return;
    running.value = true;
    scanned.value = 0;
    try {
      await api.startFindingsReindex();
      toast.info('Scanning analysis reports');
      poll();
    } catch (err) {
      running.value = false;
      toast.error(`Could not start indexing: ${err.message}`);
    }
  }

  async function open(slug) {
    detailLoading.value = true;
    detail.value = { slug, findings: [], total: 0, truncated: false };
    try {
      detail.value = await api.pluginFindings(slug);
    } catch (err) {
      toast.error(`Could not load findings: ${err.message}`);
    } finally {
      detailLoading.value = false;
    }
  }

  /** Re-fetch the open plugin's findings (after a verdict change). */
  async function refreshDetail() {
    if (!detail.value?.slug) return;
    const slug = detail.value.slug;
    detailLoading.value = true;
    try {
      detail.value = await api.pluginFindings(slug);
    } catch { /* keep the stale detail */ }
    finally { detailLoading.value = false; }
  }

  function close() {
    detail.value = null;
  }

  onScopeDispose(() => {
    disposed = true;
    clearTimeout(timer);
  });

  probe();

  return {
    available, indexedAt, running, percent, scanned, total,
    detail, detailLoading,
    reindex, open, close, probe, refreshDetail,
  };
}
