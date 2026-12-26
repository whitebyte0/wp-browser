import { computed } from 'vue';
import { BaseButton } from './ui/BaseButton.js';

/**
 * Scanner control room: coverage per tool, start (resume missing / full),
 * stop (graceful / kill), live progress and the current job's errors.
 * One scanner runs at a time - enforced server-side (pagefile constraint).
 */
export const ScannerPanel = {
  name: 'ScannerPanel',
  components: { BaseButton },
  props: {
    scanners: { type: Object, required: true },   // useScanners
  },
  setup(props) {
    const s = props.scanners;

    const jobs = computed(() => {
      const st = s.status.value || {};
      return [
        { tool: 'semgrep', label: 'Semgrep', okKey: 'semgrep', hint: 'pattern + taint rules' },
        { tool: 'psalm', label: 'Psalm', okKey: 'php', hint: 'taint traces (slow: ~1-2 min/plugin)' },
      ].map((t) => ({
        ...t,
        coverage: s.coverage.value[t.tool] || { done: 0, total: 0 },
        available: Boolean(s.toolsOk.value[t.okKey]),
        isActiveHere: st.running && st.tool === t.tool,
      }));
    });

    const errors = computed(() => {
      const list = JSON.parse(s.status.value?.errors_json || '[]');
      return list.slice(-8).reverse();
    });

    const covPct = (c) => (c.total ? Math.round((c.done / c.total) * 100) : 0);

    const skippedFor = (tool) => s.status.value?.skipped?.[tool] || 0;

    /** last corpus download summary, shown next to the last-scan line */
    const downloadSummary = computed(() => {
      const dl = s.download.value;
      if (!dl?.finished_at) return '';
      const state = dl.last_error ? `failed (${dl.last_error})` : 'done';
      return `corpus download ${state} — ${dl.last_line || 'finished'}`.slice(0, 140);
    });

    const lastLine = computed(() => {
      const st = s.status.value;
      if (!st?.finished_at) return '';
      const parts = [`last: ${st.tool} ${st.phase} ${st.done_count || 0}/${st.total || 0}`];
      if (st.started_at) {
        const secs = Math.max(1, Math.round((new Date(st.finished_at) - new Date(st.started_at)) / 1000));
        parts.push(`in ${secs >= 90 ? Math.round(secs / 60) + ' min' : secs + ' s'}`);
      }
      return parts.join(' ');
    });

    return { jobs, errors, covPct, skippedFor, downloadSummary, lastLine };
  },
  template: `
    <div>
      <div class="banner banner--info">
        One scanner at a time. If a scanner is already running from a shell, let it finish before
        starting one here - they share the same report files.
      </div>

      <div class="controls">
        <span class="faint" v-if="scanners.active.value">
          {{ scanners.status.value?.tool }} — {{ scanners.phase.value }},
          {{ scanners.status.value?.done_count || 0 }}/{{ scanners.status.value?.total }}
          ({{ scanners.percent.value }}%)<span v-if="scanners.status.value?.failed_count">,
            {{ scanners.status.value.failed_count }} failed</span>
          — current: {{ scanners.status.value?.current_slug || '…' }}
        </span>
        <span class="faint" v-else-if="scanners.download.value?.running">
          corpus download — {{ scanners.download.value.last_line || 'starting…' }}
        </span>
        <span class="faint" v-else>{{ lastLine }}<template v-if="downloadSummary"> · {{ downloadSummary }}</template></span>
        <span class="spacer"></span>
        <BaseButton
          variant="quiet" size="sm"
          :disabled="scanners.download.value?.running || scanners.active.value"
          title="Re-download every plugin's zip at the catalog version and extract it into the scan corpus (tools/download_plugins.py). Run Fetch latest first to target newest versions."
          @click="scanners.downloadCorpus()"
        >{{ scanners.download.value?.running ? 'Downloading…' : 'Download corpus' }}</BaseButton>
        <BaseButton variant="quiet" size="sm" @click="scanners.refresh()">Refresh</BaseButton>
      </div>

      <div v-if="scanners.download.value?.running" class="banner banner--info" style="display:block">
        <div><strong>Downloading corpus…</strong> fetching and extracting plugins into the scan corpus.</div>
        <div class="progress" style="margin:8px 0 4px" :title="scanners.download.value.last_line || ''">
          <div class="progress-bar" :style="{ width: scanners.downloadPct.value + '%' }"></div>
        </div>
        <div class="faint" style="font-size:var(--fs-xs); font-family:var(--font-mono)">
          {{ scanners.download.value.last_line || 'starting…' }}
        </div>
      </div>

      <div class="progress" v-if="scanners.active.value || scanners.status.value?.reindexing">
        <div class="progress-bar" :style="{ width: scanners.percent.value + '%' }"></div>
      </div>
      <div class="faint" v-if="scanners.status.value?.reindexing" style="margin-bottom:8px">
        indexing fresh findings…
      </div>

      <div class="lab-grid">
        <div v-for="job in jobs" :key="job.tool" class="lab-row" :class="{ 'is-running': job.isActiveHere }">
          <div style="min-width:0">
            <div class="lab-slug">{{ job.label }}</div>
            <div class="lab-detail">
              {{ job.coverage.done }} / {{ job.coverage.total }} plugins scanned
              <span class="badge badge--neutral">{{ covPct(job.coverage) }}%</span>
              <span class="faint">{{ job.hint }}</span>
              <span v-if="skippedFor(job.tool)" class="faint" style="color:var(--danger, inherit)">
                {{ skippedFor(job.tool) }} skipped (engine crashes, see tools/{{ job.tool }}-skip.txt)
              </span>
            </div>
            <div class="progress" style="max-width:280px; margin-top:6px">
              <div class="progress-bar" :style="{ width: covPct(job.coverage) + '%' }"></div>
            </div>
          </div>
          <div class="lab-actions">
            <BaseButton
              size="sm" variant="default"
              :disabled="scanners.active.value || scanners.download.value?.running || !job.available"
              :title="job.available ? 'Scan plugins that have no report yet' : 'Tool not available on this machine'"
              @click="scanners.start(job.tool, 'missing', { parallel: 3 })"
            >Scan missing</BaseButton>
            <BaseButton
              size="sm" variant="quiet"
              :disabled="scanners.active.value || scanners.download.value?.running || !job.available"
              title="Delete nothing - re-runs and overwrites every plugin's report"
              @click="scanners.start(job.tool, 'all', { force: true, parallel: 3 })"
            >Full rescan</BaseButton>
          </div>
        </div>
      </div>

      <div class="controls" v-if="scanners.active.value">
        <span class="spacer"></span>
        <BaseButton
          size="sm" variant="danger"
          :disabled="scanners.phase.value === 'stopping' && scanners.status.value?.stop_mode === 'kill'"
          @click="scanners.stop('kill')"
        >Kill now</BaseButton>
        <BaseButton
          size="sm" variant="quiet"
          :disabled="scanners.phase.value === 'stopping'"
          @click="scanners.stop('graceful')"
        >Stop after current plugin</BaseButton>
      </div>

      <div v-if="errors.length" class="panel" style="margin-top:12px">
        <div class="empty-title">Errors (latest first)</div>
        <div v-for="(e, i) in errors" :key="i" class="lab-detail">
          <code class="mono">{{ e.slug }}</code> — {{ e.error }}
        </div>
      </div>
    </div>
  `,
};
