import { computed, ref } from 'vue';
import { BaseButton } from './ui/BaseButton.js';

/**
 * Replaces the server-rendered /lab page. Same endpoints, but the corpus is
 * the plugin list already loaded here, and failures surface instead of
 * showing a permanently stuck "starting...".
 */
export const LabPanel = {
  name: 'LabPanel',
  components: { BaseButton },
  props: {
    plugins: { type: Array, default: () => [] },   // catalog, for display names
    lab: { type: Object, required: true },
  },
  setup(props) {
    const filter = ref('');
    const rw = ref(false);
    const onlyRunning = ref(false);

    const names = computed(() =>
      new Map(props.plugins.map((p) => [p.slug, p.name])));

    const rows = computed(() => {
      const q = filter.value.trim().toLowerCase();
      const instances = props.lab.instances.value || {};

      // Spawnable set is what exists on disk; fold in any instance that is
      // running for something no longer in the corpus.
      const slugs = new Set(props.lab.corpus.value);
      Object.keys(instances).forEach((s) => slugs.add(s));

      const out = [];
      for (const slug of slugs) {
        const instance = instances[slug] || null;
        const isRunning = instance && !instance.starting && !instance.error
          && instance.state !== 'stopped';
        if (onlyRunning.value && !isRunning) continue;
        const name = names.value.get(slug) || slug;
        if (q && !slug.toLowerCase().includes(q) && !name.toLowerCase().includes(q)) continue;
        out.push({ slug, name, instance });
      }

      // Running first, then starting, then the rest.
      return out.sort((a, b) => rank(b.instance) - rank(a.instance) || a.slug.localeCompare(b.slug));
    });

    function rank(instance) {
      if (!instance) return 0;
      if (instance.error) return 1;
      if (instance.starting) return 2;
      if (instance.state === 'stopped') return 2.5;
      return 3;
    }

    async function copy(text) {
      try { await navigator.clipboard.writeText(text); } catch { /* clipboard may be blocked */ }
    }

    return { filter, rw, onlyRunning, rows, copy };
  },
  template: `
    <div>
      <div v-if="!lab.statusKnown.value" class="banner banner--warn">
        Docker unreachable — lab status may be stale. Start Docker Desktop, then Refresh.
      </div>

      <div v-if="!lab.dockerReady.value" class="banner banner--warn">
        Docker engine is not reachable — start Docker Desktop before spawning an instance.
      </div>

      <div class="controls">
        <div class="field">
          <label for="lab-filter">Filter</label>
          <input id="lab-filter" class="control" type="search" placeholder="slug" v-model="filter">
        </div>
        <label class="field toggle">
          <input type="checkbox" v-model="onlyRunning">
          <span>Only running</span>
        </label>
        <label class="field toggle" title="Mount the plugin writable instead of read-only">
          <input type="checkbox" v-model="rw">
          <span>Spawn writable</span>
        </label>
        <span class="spacer"></span>
        <span class="faint">{{ lab.runningCount.value }} running</span>
        <BaseButton variant="quiet" size="sm" @click="lab.refresh()">Refresh</BaseButton>
      </div>

      <div class="lab-grid">
        <div
          v-for="row in rows" :key="row.slug"
          class="lab-row"
          :class="{
            'is-running': row.instance && !row.instance.starting && !row.instance.error && row.instance.state !== 'stopped',
            'is-error': row.instance && row.instance.error
          }"
        >
          <div style="min-width:0">
            <div class="lab-slug">{{ row.slug }}</div>

            <div v-if="row.instance && row.instance.error" class="lab-detail" style="color:var(--danger)">
              {{ row.instance.error }}
            </div>

            <div v-else-if="row.instance && row.instance.starting" class="lab-detail">
              Starting — first run pulls the WordPress and MariaDB images.
            </div>

            <div v-else-if="row.instance && row.instance.state === 'stopped'" class="lab-detail">
              Containers exited (stopped outside this app) — Stop cleans up, Spawn restarts.
            </div>

            <div v-else-if="row.instance" class="lab-detail">
              <a :href="row.instance.url" target="_blank" rel="noopener">{{ row.instance.url }}</a>
              <span>admin <code class="cred">admin / admin123</code></span>
              <span>subscriber <code class="cred">labsub / sub123</code></span>
              <span v-if="row.instance.subscriber_app_password">
                app password
                <code class="cred">{{ row.instance.subscriber_app_password }}</code>
                <BaseButton
                  size="sm" variant="quiet"
                  @click="copy(row.instance.subscriber_app_password)"
                >Copy</BaseButton>
              </span>
              <span class="badge badge--neutral">{{ row.instance.ro ? 'read-only' : 'writable' }}</span>
            </div>

            <div v-else class="lab-detail faint">{{ row.name }}</div>
          </div>

          <div class="lab-actions">
            <BaseButton
              v-if="!row.instance || row.instance.error || row.instance.state === 'stopped'"
              size="sm" variant="default"
              :disabled="lab.pending.value.has(row.slug) || !lab.dockerReady.value"
              :title="lab.dockerReady.value ? 'Start an isolated WordPress instance' : 'Docker is not running'"
              @click="lab.spawn(row.slug, rw)"
            >Spawn</BaseButton>
            <BaseButton
              v-if="row.instance && !row.instance.error && !row.instance.starting"
              size="sm" variant="danger"
              :disabled="lab.pending.value.has(row.slug)"
              @click="lab.stop(row.slug)"
            >Stop</BaseButton>
          </div>
        </div>
      </div>

      <div v-if="!rows.length" class="panel empty">
        <div class="empty-title">{{ lab.loading.value ? 'Loading corpus…' : 'No plugins in the corpus' }}</div>
        <div class="faint">
          The lab spawns plugins extracted under
          <code class="mono">{{ lab.corpusRoot.value || '~/Documents/wp-labs/plugins' }}</code>.
        </div>
      </div>
    </div>
  `,
};
