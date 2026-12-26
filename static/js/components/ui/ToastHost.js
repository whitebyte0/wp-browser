import { useToast } from '../../composables/useToast.js';

/** Floating notification stack. Overlays the page; never occupies layout. */
export const ToastHost = {
  name: 'ToastHost',
  setup() {
    const { toasts, dismiss } = useToast();
    return { toasts, dismiss };
  },
  template: `
    <div class="toasts">
      <transition-group name="toast">
        <div
          v-for="t in toasts"
          :key="t.id"
          class="toast"
          :class="'toast--' + t.type"
          @click="dismiss(t.id)"
          role="status"
        >{{ t.message }}</div>
      </transition-group>
    </div>
  `,
};
