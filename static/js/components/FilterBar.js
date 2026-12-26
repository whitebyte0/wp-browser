import { BaseButton } from './ui/BaseButton.js';

export const FilterBar = {
  name: 'FilterBar',
  components: { BaseButton },
  props: {
    filters: { type: Object, required: true },
    vdp: { type: Object, required: true },        // useVdpCheck
    findings: { type: Object, required: true },   // useFindings
    fetching: Boolean,
  },
  emits: ['refetch'],
  template: `
    <div class="controls">
      <div class="field">
        <label for="f-installs">Min installs</label>
        <input
          id="f-installs" class="control control--sm" type="number"
          min="0" step="10000" v-model.number="filters.minInstalls"
        >
      </div>

      <div class="field">
        <label for="f-search">Search</label>
        <input
          id="f-search" class="control" type="search"
          placeholder="name or slug" v-model.trim="filters.search"
        >
      </div>

      <div class="field">
        <label for="f-vdp">VDP</label>
        <select id="f-vdp" class="control control--sm" v-model="filters.vdp">
          <option value="all">All</option>
          <option value="active">Active</option>
          <option value="no">None</option>
          <option value="unknown">Unknown</option>
        </select>
      </div>

      <div class="field">
        <label for="f-findings">Findings</label>
        <select id="f-findings" class="control control--sm" v-model="filters.findings">
          <option value="all">All</option>
          <option value="with">With</option>
          <option value="without">Clean</option>
        </select>
      </div>

      <label class="field toggle">
        <input type="checkbox" v-model="filters.testedOnly">
        <span>Tested only</span>
      </label>

      <span class="spacer"></span>

      <BaseButton variant="primary" :disabled="fetching" @click="$emit('refetch')">
        {{ fetching ? 'Fetching...' : 'Fetch latest' }}
      </BaseButton>

      <BaseButton
        variant="default" :disabled="vdp.running.value"
        title="Check plugins whose VDP status is still unknown"
        @click="vdp.start(false)"
      >{{ vdp.label.value }}</BaseButton>

      <BaseButton
        variant="quiet" :disabled="vdp.running.value"
        title="Re-check every plugin, including ones already checked"
        @click="vdp.start(true)"
      >Re-check all</BaseButton>

      <BaseButton
        v-if="findings.available.value !== false"
        variant="quiet" :disabled="findings.running.value"
        title="Rescan the static-analysis reports"
        @click="findings.reindex()"
      >{{ findings.running.value ? 'Indexing ' + findings.percent.value + '%' : 'Reindex findings' }}</BaseButton>

      <div v-if="vdp.running.value" class="progress" :title="vdp.checked.value + ' / ' + vdp.total.value">
        <div class="progress-bar" :style="{ width: vdp.percent.value + '%' }"></div>
      </div>

      <span
        v-if="!vdp.running.value && vdp.rateLimited.value"
        class="faint" :title="vdp.lastError.value"
      >rate-limited, backing off</span>
    </div>
  `,
};
