import { computed, onScopeDispose, ref } from 'vue';
import { api } from '../api.js';
import { useToast } from './useToast.js';

const ACTIVE_POLL_MS = 2000;
const IDLE_POLL_MS = 15000;

/**
 * Scanner lifecycle (semgrep / psalm over the wp-labs corpus).
 *
 * One job slot server-side; this composable observes its state - coverage,
 * live progress, stop - and polls fast while a job runs, slowly at idle.
 */
export function useScanners(onFinished) {
  const toast = useToast();

  const status = ref(null);
  const loading = ref(false);

  let timer = null;
  let disposed = false;
  let wasActive = false;

  const active = computed(() => Boolean(status.value?.running));
  const phase = computed(() => status.value?.phase || 'idle');
  const coverage = computed(() => status.value?.coverage || {});
  const toolsOk = computed(() => status.value?.tools_ok || {});
  const download = computed(() => status.value?.download || {});
  const percent = computed(() => {
    const s = status.value;
    return s?.total ? Math.round(((s.done_count || 0) / s.total) * 100) : 0;
  });
  /** "[123/788] …" from the downloader log → 0-100 (100 once DONE). */
  const downloadPct = computed(() => {
    const dl = download.value;
    if (!dl.running) return 0;
    const m = /\[(\d+)\/(\d+)\]/.exec(dl.last_line || '');
    if (m) return Math.min(100, Math.round((m[1] / m[2]) * 100));
    return dl.last_line?.startsWith('DONE') ? 100 : 3; // indeterminate start
  });

  function schedulePoll(ms) {
    clearTimeout(timer);
    if (disposed) return;
    timer = setTimeout(refresh, ms);
  }

  async function refresh() {
    const wasDownloading = download.value.running;
    try {
      status.value = await api.scanStatus();
    } catch {
      // transient; keep whatever we had
    }
    if (wasDownloading && !download.value.running) {
      if (download.value.last_error) toast.error(`Corpus download failed: ${download.value.last_error}`);
      else toast.success('Corpus download finished');
    }
    if (active.value || status.value?.reindexing) {
      wasActive = true;
      schedulePoll(ACTIVE_POLL_MS);
    } else {
      if (wasActive) {
        wasActive = false;
        toast.success(`Scan ${phase.value}`);
        await onFinished?.();   // corpus/fresh findings refresh
      }
      schedulePoll(download.value.running ? ACTIVE_POLL_MS : IDLE_POLL_MS);
    }
  }

  async function downloadCorpus() {
    try {
      await api.scanDownloadCorpus();
      toast.info('Corpus download started (re-downloads every plugin at the catalog version)');
      wasActive = true;
      await refresh();
    } catch (err) {
      toast.error(`Could not start download: ${err.message}`);
    }
  }

  async function start(tool, scope, extra) {
    loading.value = true;
    try {
      await api.scanStart(tool, scope, extra);
      toast.info(`Started ${tool} (${scope})`);
      wasActive = true;
      await refresh();
    } catch (err) {
      toast.error(`Could not start: ${err.message}`);
    } finally {
      loading.value = false;
    }
  }

  async function stop(mode = 'graceful') {
    try {
      await api.scanStop(mode);
      toast.info(mode === 'kill'
        ? 'Killing the current scanner process'
        : 'Stopping after the current plugin');
      await refresh();
    } catch (err) {
      toast.error(`Could not stop: ${err.message}`);
    }
  }

  onScopeDispose(() => {
    disposed = true;
    clearTimeout(timer);
  });

  loading.value = true;
  refresh().finally(() => { loading.value = false; });

  return { status, loading, active, phase, coverage, toolsOk, download, downloadPct, percent, refresh, start, stop, downloadCorpus };
}
