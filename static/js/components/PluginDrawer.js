import { computed } from 'vue';
import { CATEGORY_LABEL, formatInstalls, patchstackUrl } from '../format.js';
import { BaseButton } from './ui/BaseButton.js';
import { VdpCell } from './VdpCell.js';

const SEVERITY_CLASS = { high: 'badge--danger', medium: 'badge--warn', low: 'badge--neutral' };

export const PluginDrawer = {
  name: 'PluginDrawer',
  components: { BaseButton, VdpCell },
  props: {
    plugin: { type: Object, required: true },
    detail: { type: Object, default: null },
    loading: Boolean,
    labInstance: { type: Object, default: null },
    labBusy: Boolean,
    setVerdict: { type: Function, required: true },
  },
  emits: ['close', 'download', 'toggle-tested', 'spawn', 'stop'],
  setup(props) {
    const findings = computed(() => props.detail?.findings || []);

    // Group by category so a plugin with 200 SQLi hits reads as one section.
    const groups = computed(() => {
      const map = new Map();
      for (const f of findings.value) {
        if (!map.has(f.category)) map.set(f.category, []);
        map.get(f.category).push(f);
      }
      return [...map.entries()].map(([key, items]) => ({
        key,
        label: CATEGORY_LABEL[key] || key,
        items,
      }));
    });

    return {
      findings, groups, formatInstalls, patchstackUrl,
      severityClass: (s) => SEVERITY_CLASS[s] || 'badge--neutral',
    };
  },
  template: `
    <div>
      <div class="drawer-backdrop" @click="$emit('close')"></div>

      <aside class="drawer" role="dialog" aria-label="Plugin detail">
        <header class="drawer-head">
          <div style="flex:1; min-width:0">
            <div class="drawer-title">{{ plugin.name }}</div>
            <div class="plugin-slug">{{ plugin.slug }}</div>
          </div>
          <BaseButton variant="quiet" size="sm" @click="$emit('close')" title="Close">Close</BaseButton>
        </header>

        <div class="drawer-body">
          <section class="drawer-section">
            <div class="meta-grid">
              <span class="meta-key">Installs</span>
              <span class="meta-val mono">{{ formatInstalls(plugin.active_installs) }}</span>

              <span class="meta-key">Version</span>
              <span class="meta-val mono">{{ plugin.version || '—' }}</span>

              <span class="meta-key">Updated</span>
              <span class="meta-val">{{ plugin.last_updated || '—' }}</span>

              <span class="meta-key">VDP</span>
              <span class="meta-val"><VdpCell :status="plugin.vdp_status" /></span>

              <span class="meta-key">Description</span>
              <span class="meta-val dim">{{ plugin.description }}</span>
            </div>

            <div style="display:flex; gap:var(--sp-2); margin-top:var(--sp-4); flex-wrap:wrap">
              <BaseButton size="sm" variant="default" @click="$emit('download', plugin)">Download</BaseButton>
              <BaseButton
                size="sm" variant="default"
                @click="$emit('toggle-tested', plugin, !plugin.tested)"
              >{{ plugin.tested ? 'Unmark tested' : 'Mark tested' }}</BaseButton>
              <a class="btn btn--quiet btn--sm" :href="patchstackUrl(plugin.slug)" target="_blank" rel="noopener">
                Patchstack
              </a>
              <BaseButton
                v-if="!labInstance" size="sm" variant="quiet" :disabled="labBusy"
                title="Start an isolated WordPress instance with this plugin"
                @click="$emit('spawn', plugin.slug)"
              >Spawn lab</BaseButton>
              <template v-else>
                <a
                  v-if="labInstance.url" class="btn btn--quiet btn--sm"
                  :href="labInstance.url" target="_blank" rel="noopener"
                >Open {{ labInstance.url }}</a>
                <BaseButton size="sm" variant="danger" :disabled="labBusy" @click="$emit('stop', plugin.slug)">
                  Stop lab
                </BaseButton>
              </template>
            </div>
          </section>

          <section class="drawer-section">
            <div class="drawer-section-title">
              Static analysis
              <span v-if="detail" class="faint">
                &middot; {{ detail.total }} finding{{ detail.total === 1 ? '' : 's' }}
                <template v-if="detail.truncated">(showing first {{ findings.length }})</template>
              </span>
            </div>

            <div v-if="loading" class="empty">Loading findings…</div>

            <div v-else-if="!findings.length" class="empty">
              <div class="empty-title">No findings for this plugin</div>
              <div class="faint">Either the analysis is clean or no report exists yet.</div>
            </div>

            <div v-else>
              <div v-for="g in groups" :key="g.key" style="margin-bottom:var(--sp-5)">
                <div class="chips" style="margin-bottom:var(--sp-2)">
                  <span class="chip" :class="'cat-' + g.key">
                    {{ g.label }}<span class="chip-count">{{ g.items.length }}</span>
                  </span>
                </div>

                <div
                  v-for="(f, i) in g.items" :key="g.key + i"
                  class="finding"
                >
                  <div class="finding-head">
                    <span class="badge" :class="severityClass(f.severity)">{{ f.severity }}</span>
                    <span class="mono faint">{{ f.tool }}</span>
                    <span class="mono">{{ f.type }}</span>
                    <span v-if="f.verdict === 'fp'" class="badge badge--danger" title="Triaged: false positive">FP</span>
                    <span v-else-if="f.verdict === 'tested'" class="badge badge--ok" title="Triaged: checked, gate holds">tested</span>
                    <span v-else-if="f.verdict === 'confirmed'" class="badge badge--info" title="Confirmed real">confirmed</span>
                    <span v-else class="badge badge--neutral faint" title="Not triaged yet">new</span>
                    <span class="spacer"></span>
                    <button
                      v-if="f.verdict !== 'fp'"
                      class="btn btn--quiet btn--sm" title="Mark as false positive (persists across scans)"
                      @click="setVerdict(f, 'fp')"
                    >FP</button>
                    <button
                      v-if="f.verdict !== 'tested'"
                      class="btn btn--quiet btn--sm" title="Mark as tested - gate holds (persists across scans)"
                      @click="setVerdict(f, 'tested')"
                    >tested</button>
                  </div>

                  <div class="finding-msg">{{ f.message }}</div>
                  <div class="finding-loc">{{ f.file }}<template v-if="f.line">:{{ f.line }}</template></div>

                  <pre v-if="f.snippet" class="code">{{ f.snippet }}</pre>

                  <!-- Psalm's source -> sink chain: how attacker input reaches
                       the dangerous call. -->
                  <div v-if="f.trace && f.trace.length" class="trace">
                    <div v-for="(s, si) in f.trace" :key="si" class="trace-step">
                      <div class="trace-label">
                        <span class="faint">{{ si === 0 ? 'source' : (si === f.trace.length - 1 ? 'sink' : '↓') }}</span>
                        {{ s.label }}
                      </div>
                      <div v-if="s.file" class="trace-loc">{{ s.file }}:{{ s.line }}</div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </section>
        </div>
      </aside>
    </div>
  `,
};
