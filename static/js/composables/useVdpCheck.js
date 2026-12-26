import { computed, onScopeDispose, ref } from 'vue';
import { api } from '../api.js';
import { useToast } from './useToast.js';

const POLL_MS = 2000;

/**
 * Drives the Patchstack VDP scan.
 *
 * The server keeps one persistent background worker (vdp.py); the buttons
 * only wake/reprioritize it, and this composable observes its real state -
 * progress, errors, and rate-limit backoff - instead of inferring progress
 * from how many rows are still 'unknown'.
 */
export function useVdpCheck(onProgress) {
  const toast = useToast();

  const running = ref(false);
  const checked = ref(0);
  const total = ref(0);
  const rateLimited = ref(false);
  const lastError = ref('');
  const disposed = ref(false);

  let timer = null;

  const percent = computed(() =>
    total.value ? Math.round((checked.value / total.value) * 100) : 0);

  const label = computed(() =>
    running.value ? `Checking ${percent.value}%` : 'Check VDP');

  function stopPolling() {
    clearTimeout(timer);
    timer = null;
  }

  async function poll() {
    if (disposed.value) return;
    let status;
    try {
      status = await api.vdpStatus();
    } catch {
      timer = setTimeout(poll, POLL_MS);   // transient; keep watching
      return;
    }

    total.value = status.total || 0;
    checked.value = status.checked || 0;
    rateLimited.value = Boolean(status.rate_limited);
    lastError.value = status.last_error || '';

    await onProgress?.();

    if (!status.running && !status.rate_limited) {
      running.value = false;
      stopPolling();
      toast.success('VDP check complete');
      return;
    }
    if (status.rate_limited && !rateLimitedWarned) {
      rateLimitedWarned = true;
      toast.error('Patchstack rate limit hit - backing off, scan will resume');
    }
    timer = setTimeout(poll, POLL_MS);
  }

  let rateLimitedWarned = false;

  async function start(recheckAll = false) {
    if (running.value) return;
    running.value = true;
    checked.value = 0;
    rateLimitedWarned = false;
    try {
      await api.startVdpCheck(recheckAll);
      toast.info(recheckAll ? 'Re-checking every plugin' : 'Checking plugins with unknown VDP status');
      stopPolling();
      poll();
    } catch (err) {
      running.value = false;
      toast.error(`Could not start check: ${err.message}`);
    }
  }

  /** Re-attach to the background worker's run, if one is active. */
  async function resume() {
    try {
      const status = await api.vdpStatus();
      if (status.running) {
        running.value = true;
        total.value = status.total || 0;
        checked.value = status.checked || 0;
        toast.info('Reattached to a VDP check already running');
        poll();
      }
    } catch {
      // Nothing to resume.
    }
  }

  onScopeDispose(() => {
    disposed.value = true;
    stopPolling();
  });

  return { running, percent, label, checked, total, rateLimited, lastError, start, resume };
}
