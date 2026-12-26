import { computed } from 'vue';
import { formatInstalls } from '../format.js';

export const StatCards = {
  name: 'StatCards',
  props: { stats: { type: Object, required: true } },
  setup(props) {
    const cards = computed(() => {
      const s = props.stats || {};
      return [
        { label: 'Plugins', value: s.total ?? '-', tone: '' },
        { label: 'Tested', value: s.tested ?? '-', tone: 'is-accent' },
        { label: 'Active VDP', value: s.vdp_active ?? '-', tone: 'is-ok' },
        { label: 'No VDP', value: s.vdp_no ?? '-', tone: 'is-danger' },
        { label: 'With findings', value: s.findings_plugins ?? '-', tone: '' },
        { label: 'Findings', value: formatInstalls(s.findings_total ?? 0), tone: '' },
      ];
    });
    return { cards };
  },
  template: `
    <div class="stats">
      <div v-for="c in cards" :key="c.label">
        <div class="stat-value" :class="c.tone">{{ c.value }}</div>
        <div class="stat-label">{{ c.label }}</div>
      </div>
    </div>
  `,
};
