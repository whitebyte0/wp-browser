import { computed, onMounted, onUnmounted, ref } from 'vue';
import { api } from '../api.js';
import { formatRelative } from '../format.js';
import { usePlugins } from '../composables/usePlugins.js';
import { useVdpCheck } from '../composables/useVdpCheck.js';
import { useFindings } from '../composables/useFindings.js';
import { useLab } from '../composables/useLab.js';
import { usePocs } from '../composables/usePocs.js';
import { useScanners } from '../composables/useScanners.js';
import { useToast } from '../composables/useToast.js';
import { useTheme } from '../composables/useTheme.js';

import { BaseButton } from './ui/BaseButton.js';
import { ToastHost } from './ui/ToastHost.js';
import { StatCards } from './StatCards.js';
import { FilterBar } from './FilterBar.js';
import { PluginTable } from './PluginTable.js';
import { PluginDrawer } from './PluginDrawer.js';
import { LabPanel } from './LabPanel.js';
import { PocPanel } from './PocPanel.js';
import { ScannerPanel } from './ScannerPanel.js';

const TABS = [
  { id: 'corpus', label: 'Corpus' },
  { id: 'scanners', label: 'Scanners' },
  { id: 'pocs', label: 'PoCs' },
  { id: 'lab', label: 'Lab' },
];

function currentTab() {
  const id = (location.hash || '').replace(/^#\/?/, '');
  return TABS.some((t) => t.id === id) ? id : 'corpus';
}

export const AppShell = {
  name: 'AppShell',
  components: {
    BaseButton, ToastHost, StatCards, FilterBar, PluginTable, PluginDrawer, LabPanel, PocPanel, ScannerPanel,
  },
  setup() {
    const toast = useToast();
    const theme = useTheme();
    const corpus = usePlugins();
    const lab = useLab();

    const tab = ref(currentTab());
    const fetching = ref(false);
    const selected = ref(null);

    // Findings and VDP both mutate rows the table is showing; refresh in place
    // so object identity survives and Vue patches only what changed.
    const findings = useFindings(() => corpus.load());
    const vdp = useVdpCheck(() => corpus.refreshInPlace());
    // A finished scan reindexes findings server-side; reload the corpus after.
    const scanners = useScanners(() => { findings.probe(); corpus.refreshInPlace(); });
    const pocs = usePocs();

    const onHashChange = () => { tab.value = currentTab(); };

    function go(id) {
      tab.value = id;
      location.hash = `#/${id}`;
    }

    async function refetchCatalog() {
      fetching.value = true;
      try {
        await corpus.refetchCatalogFromApi();
      } finally {
        fetching.value = false;
      }
    }

    function openPlugin(plugin) {
      selected.value = plugin;
      findings.open(plugin.slug);
    }

    function closePlugin() {
      selected.value = null;
      findings.close();
    }

    async function setFindingVerdict(f, verdict) {
      try {
        await api.setFindingVerdict({
          tool: f.tool, slug: selected.value?.slug, rule: f.type,
          rel: f.rel || f.file, line: f.line, verdict,
        });
        await findings.refreshDetail();
      } catch (err) {
        toast.error(`Could not save verdict: ${err.message}`);
      }
    }

    const selectedInstance = computed(() =>
      selected.value ? (lab.instances.value?.[selected.value.slug] || null) : null);

    const indexedLabel = computed(() => formatRelative(findings.indexedAt.value));

    const onKey = (e) => { if (e.key === 'Escape' && selected.value) closePlugin(); };

    onMounted(() => {
      window.addEventListener('hashchange', onHashChange);
      window.addEventListener('keydown', onKey);
      vdp.resume();
    });
    onUnmounted(() => {
      window.removeEventListener('hashchange', onHashChange);
      window.removeEventListener('keydown', onKey);
    });

    return {
      TABS, tab, go, theme, corpus, vdp, findings, lab, scanners, pocs, toast,
      fetching, refetchCatalog, selected, selectedInstance,
      openPlugin, closePlugin, indexedLabel, setFindingVerdict,
    };
  },
  template: `
    <div>
      <header class="app-header">
        <span class="app-title">Plugin Research</span>

        <nav class="tabs">
          <button
            v-for="t in TABS" :key="t.id"
            class="tab" :class="{ 'is-active': tab === t.id }"
            @click="go(t.id)"
          >{{ t.label }}</button>
        </nav>

        <span class="header-spacer"></span>

        <span class="faint nowrap" :title="'Findings index last built ' + indexedLabel">
          index {{ indexedLabel }}
        </span>

        <BaseButton
          variant="quiet" size="sm"
          :title="'Switch to ' + (theme.isDark.value ? 'light' : 'dark') + ' theme'"
          @click="theme.toggle()"
        >{{ theme.isDark.value ? 'Light' : 'Dark' }}</BaseButton>
      </header>

      <main class="page">
        <template v-if="tab === 'corpus'">
          <StatCards :stats="corpus.stats.value" />

          <FilterBar
            :filters="corpus.filters"
            :vdp="vdp"
            :findings="findings"
            :fetching="fetching"
            @refetch="refetchCatalog"
          />

          <div v-if="findings.available.value === false" class="banner banner--info">
            No static-analysis reports found. Run the analysis pipeline in
            <code class="mono">~/Documents/wp-labs/tools</code> to populate the findings column.
          </div>

          <PluginTable
            :rows="corpus.sorted.value"
            :sort-key="corpus.sortKey.value"
            :sort-dir="corpus.sortDir.value"
            :loading="corpus.loading.value"
            @sort="corpus.sortBy"
            @toggle-tested="corpus.setTested"
            @download="corpus.download"
            @open="openPlugin"
          />
        </template>

        <ScannerPanel v-else-if="tab === 'scanners'" :scanners="scanners" />

        <PocPanel v-else-if="tab === 'pocs'" :pocs="pocs" />

        <LabPanel v-else :plugins="corpus.plugins.value" :lab="lab" />
      </main>

      <footer class="foot">
        {{ corpus.stats.value.total || 0 }} plugins indexed
      </footer>

      <PluginDrawer
        v-if="selected"
        :plugin="selected"
        :detail="findings.detail.value"
        :loading="findings.detailLoading.value"
        :lab-instance="selectedInstance"
        :lab-busy="lab.pending.value.has(selected.slug)"
        @close="closePlugin"
        @download="corpus.download"
        @toggle-tested="corpus.setTested"
        @spawn="lab.spawn"
        @stop="lab.stop"
        :set-verdict="setFindingVerdict"
      />

      <ToastHost />
    </div>
  `,
};
