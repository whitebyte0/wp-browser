import { formatInstalls } from '../format.js';
import { BaseButton } from './ui/BaseButton.js';
import { FindingsCell } from './FindingsCell.js';
import { VdpCell } from './VdpCell.js';

const COLUMNS = [
  { key: null, label: '', cls: 'cell-check' },
  { key: 'name', label: 'Plugin' },
  { key: 'active_installs', label: 'Installs', cls: 'cell-installs' },
  { key: 'description', label: 'Description' },
  { key: 'risk', label: 'Findings', cls: 'cell-findings' },
  { key: 'vdp_status', label: 'VDP', cls: 'cell-vdp' },
  { key: null, label: '', cls: 'cell-actions' },
];

export const PluginTable = {
  name: 'PluginTable',
  components: { BaseButton, FindingsCell, VdpCell },
  props: {
    rows: { type: Array, required: true },
    sortKey: { type: String, required: true },
    sortDir: { type: String, required: true },
    loading: Boolean,
  },
  emits: ['sort', 'toggle-tested', 'download', 'open'],
  setup() {
    return { columns: COLUMNS, formatInstalls };
  },
  template: `
    <div class="panel">
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th
                v-for="(col, i) in columns" :key="i"
                :class="[col.cls, col.key && 'is-sortable', col.key === sortKey && 'is-sorted']"
                @click="col.key && $emit('sort', col.key)"
              >
                {{ col.label }}
                <span v-if="col.key" class="sort-arrow">
                  {{ col.key === sortKey ? (sortDir === 'asc' ? '▲' : '▼') : '' }}
                </span>
              </th>
            </tr>
          </thead>

          <!-- Keyed by slug: during a VDP scan Vue patches only the cells whose
               value changed rather than rebuilding the body, so hover survives
               and the table does not flash. -->
          <tbody>
            <tr
              v-for="p in rows" :key="p.slug"
              :class="{ 'is-tested': p.tested }"
              @click="$emit('open', p)"
            >
              <td class="cell-check" @click.stop>
                <input
                  type="checkbox" :checked="p.tested"
                  :aria-label="'Mark ' + p.name + ' as tested'"
                  @change="$emit('toggle-tested', p, $event.target.checked)"
                >
              </td>

              <td>
                <div class="plugin-name">{{ p.name }}</div>
                <div class="plugin-slug">{{ p.slug }}</div>
              </td>

              <td class="cell-installs">{{ formatInstalls(p.active_installs) }}</td>

              <td><div class="plugin-desc">{{ p.description }}</div></td>

              <td class="cell-findings"><FindingsCell :findings="p.findings" /></td>

              <td class="cell-vdp"><VdpCell :status="p.vdp_status" /></td>

              <td class="cell-actions" @click.stop>
                <BaseButton size="sm" variant="default" @click="$emit('download', p)">
                  Download
                </BaseButton>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="!rows.length" class="empty">
        <div class="empty-title">{{ loading ? 'Loading...' : 'No plugins match these filters' }}</div>
      </div>
    </div>
  `,
};
