import { computed } from 'vue';
import { BaseButton } from './ui/BaseButton.js';

const STATUS = {
  validated:   { label: 'Validated',   cls: 'badge--ok',     title: 'Dynamically confirmed in a lab' },
  invalidated: { label: 'Invalidated', cls: 'badge--danger', title: 'Disproven / blocked in validation' },
  cve:         { label: 'CVE',         cls: 'badge--info',   title: 'CVE assigned for this finding' },
};

/**
 * PoC report browser: markdown reports on the left (with triage status
 * badges), server-rendered markdown on the right. The status checkboxes
 * set validated / invalidated / CVE-assigned per report.
 */
export const PocPanel = {
  name: 'PocPanel',
  components: { BaseButton },
  props: {
    pocs: { type: Object, required: true },   // usePocs
  },
  setup(props) {
    const p = props.pocs;
    const reportCount = computed(() =>
      p.plugins.value.reduce((n, g) => n + g.reports.length, 0));
    const currentStatus = computed(() => p.current.value?.status || '');

    /** checkbox semantics: checking sets, unchecking the active one clears */
    function toggle(key, checked) {
      const c = p.current.value;
      if (!c) return;
      p.setStatus(c.slug, c.name, checked ? key : '');
    }

    return { p, STATUS, reportCount, currentStatus, toggle };
  },
  template: `
    <div>
      <div v-if="!p.loading.value && !p.plugins.value.length" class="banner banner--info">
        No PoC reports found under <code class="mono">{{ p.root.value || '~/wp-labs/pocs' }}</code>.
        Drop a suite there (\`<slug>/pocN-*.md\`) and it shows up here.
      </div>

      <div v-if="p.plugins.value.length" class="pocs-layout">
        <aside class="pocs-side panel">
          <div class="pocs-side-head faint">{{ p.plugins.value.length }} suites · {{ reportCount }} reports</div>
          <div v-for="g in p.plugins.value" :key="g.slug" class="pocs-group">
            <div class="lab-slug">{{ g.slug }}</div>
            <button
              v-for="r in g.reports" :key="r.name"
              class="pocs-item"
              :class="{ 'is-active': p.current.value?.slug === g.slug && p.current.value?.name === r.name }"
              @click="p.open(g.slug, r.name)"
            >
              <span class="pocs-item-name">{{ r.name.replace(/\\.md$/, '') }}</span>
              <span
                v-if="r.status && STATUS[r.status]"
                class="badge" :class="STATUS[r.status].cls"
                :title="STATUS[r.status].title"
              >{{ STATUS[r.status].label }}</span>
            </button>
          </div>
        </aside>

        <section class="panel pocs-view">
          <div v-if="p.current.value" class="pocs-crumb">
            <span class="faint mono">{{ p.current.value.slug }} / {{ p.current.value.name }}</span>
            <span class="spacer"></span>
            <label
              v-for="(s, key) in STATUS" :key="key"
              class="pocs-status" :class="'pocs-status--' + key"
              :title="s.title"
            >
              <input
                type="checkbox"
                :checked="currentStatus === key"
                @change="toggle(key, $event.target.checked)"
              >
              <span>{{ s.label }}</span>
            </label>
          </div>
          <div v-if="p.reportLoading.value" class="pocs-view-body faint">Rendering…</div>
          <div v-else-if="p.current.value" class="pocs-view-body md-body" v-html="p.current.value.html"></div>
          <div v-else class="pocs-view-body faint">Pick a report on the left.</div>
        </section>
      </div>
    </div>
  `,
};
