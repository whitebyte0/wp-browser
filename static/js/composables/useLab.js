import { computed, onScopeDispose, ref } from 'vue';
import { api } from '../api.js';
import { useToast } from './useToast.js';

const POLL_MS = 3000;
const SLOW_POLL_MS = 15000;

/**
 * Docker lab instances.
 *
 * Status comes from the server reconciled against `docker compose ls`, so
 * labs stopped outside this app disappear from the list on their own.
 * Fast polling runs while something is starting/stopping; a slow poll
 * keeps the list honest the rest of the time.
 */
export function useLab() {
  const toast = useToast();

  const instances = ref({});
  const corpus = ref([]);           // slugs actually extracted on disk
  const corpusRoot = ref('');
  const dockerReady = ref(true);
  const statusKnown = ref(true);    // false when docker was unreachable at last list
  const loading = ref(false);
  const pending = ref(new Set());   // slugs with an in-flight spawn/stop

  let timer = null;
  let slowTimer = null;
  let disposed = false;

  const list = computed(() => Object.values(instances.value));
  const runningCount = computed(() =>
    list.value.filter((i) => !i.starting && !i.error && i.state !== 'stopped').length);
  const settling = computed(() =>
    list.value.some((i) => i.starting) || pending.value.size > 0);

  async function refresh() {
    try {
      const data = await api.labList();
      instances.value = data.instances || {};
      statusKnown.value = data.docker !== false;
    } catch {
      // Lab endpoints are optional; stay quiet if unreachable.
    }
  }

  /** Only extracted plugins can be spawned, so the corpus comes from disk
   *  rather than from the dashboard's catalog table. */
  async function loadCorpus() {
    try {
      const data = await api.labCorpus();
      corpus.value = data.slugs || [];
      corpusRoot.value = data.root || '';
      dockerReady.value = Boolean(data.docker);
    } catch {
      corpus.value = [];
    }
  }

  function schedulePoll() {
    clearTimeout(timer);
    if (disposed || !settling.value) return;
    timer = setTimeout(async () => {
      await refresh();
      schedulePoll();
    }, POLL_MS);
  }

  function scheduleSlowPoll() {
    clearTimeout(slowTimer);
    if (disposed) return;
    slowTimer = setTimeout(async () => {
      await refresh();
      scheduleSlowPoll();
    }, SLOW_POLL_MS);
  }

  async function spawn(slug, rw = false) {
    pending.value = new Set(pending.value).add(slug);
    try {
      await api.labSpawn(slug, rw);
      toast.info(`Starting ${slug}${rw ? ' (writable)' : ''} - first run pulls images`);
      await refresh();
      schedulePoll();
    } catch (err) {
      toast.error(`Spawn failed: ${err.message}`);
    } finally {
      const next = new Set(pending.value);
      next.delete(slug);
      pending.value = next;
    }
  }

  async function stop(slug) {
    pending.value = new Set(pending.value).add(slug);
    try {
      await api.labStop(slug);
      toast.info(`Stopping ${slug}`);
      await refresh();
      schedulePoll();
    } catch (err) {
      toast.error(`Stop failed: ${err.message}`);
    } finally {
      const next = new Set(pending.value);
      next.delete(slug);
      pending.value = next;
    }
  }

  onScopeDispose(() => {
    disposed = true;
    clearTimeout(timer);
    clearTimeout(slowTimer);
  });

  loading.value = true;
  Promise.all([refresh(), loadCorpus()])
    .finally(() => { loading.value = false; schedulePoll(); scheduleSlowPoll(); });

  return {
    instances, corpus, corpusRoot, dockerReady, statusKnown, list, loading, pending,
    runningCount, refresh, loadCorpus, spawn, stop,
  };
}
