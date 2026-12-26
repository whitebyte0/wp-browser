import { computed } from 'vue';
import { sortedCategories } from '../format.js';

const MAX_CHIPS = 3;

export const FindingsCell = {
  name: 'FindingsCell',
  props: { findings: { type: Object, default: () => ({}) } },
  setup(props) {
    const all = computed(() => sortedCategories(props.findings?.categories));
    const shown = computed(() => all.value.slice(0, MAX_CHIPS));
    const overflow = computed(() => all.value.length - shown.value.length);
    const title = computed(() =>
      all.value.map((c) => `${c.label} ${c.count}`).join(', ') || 'No findings indexed');
    return { all, shown, overflow, title };
  },
  template: `
    <div class="chips" :title="title">
      <template v-if="all.length">
        <span
          v-for="c in shown" :key="c.key"
          class="chip" :class="'cat-' + c.key"
        >{{ c.label }}<span class="chip-count">{{ c.count }}</span></span>
        <span v-if="overflow > 0" class="chip chip--muted">+{{ overflow }}</span>
      </template>
      <span v-else class="faint">&mdash;</span>
    </div>
  `,
};
