import { computed } from 'vue';

const PRESENTATION = {
  active: { label: 'Active', cls: 'badge--ok', title: 'Vendor runs a vulnerability disclosure programme' },
  no: { label: 'None', cls: 'badge--danger', title: 'No vulnerability disclosure programme' },
  unknown: { label: 'Unknown', cls: 'badge--neutral', title: 'Not checked yet' },
};

export const VdpCell = {
  name: 'VdpCell',
  props: { status: { type: String, default: 'unknown' } },
  setup(props) {
    return { view: computed(() => PRESENTATION[props.status] || PRESENTATION.unknown) };
  },
  template: `<span class="badge" :class="view.cls" :title="view.title">{{ view.label }}</span>`,
};
