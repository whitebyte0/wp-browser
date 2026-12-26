export const BaseButton = {
  name: 'BaseButton',
  props: {
    variant: { type: String, default: 'default' },  // primary | default | quiet | danger
    size: { type: String, default: 'md' },          // md | sm
    disabled: Boolean,
    title: String,
  },
  template: `
    <button
      class="btn"
      :class="['btn--' + variant, size === 'sm' && 'btn--sm']"
      :disabled="disabled"
      :title="title"
      type="button"
    ><slot></slot></button>
  `,
};
