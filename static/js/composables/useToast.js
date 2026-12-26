import { ref } from 'vue';

/**
 * A queue rather than the single shared message div the old dashboard used --
 * a download finishing no longer erases the "check started" notice.
 */
const toasts = ref([]);
let nextId = 1;

function push(message, type, ms) {
  const id = nextId++;
  toasts.value.push({ id, message, type });
  if (ms > 0) setTimeout(() => dismiss(id), ms);
  return id;
}

function dismiss(id) {
  const i = toasts.value.findIndex((t) => t.id === id);
  if (i !== -1) toasts.value.splice(i, 1);
}

export function useToast() {
  return {
    toasts,
    dismiss,
    success: (m, ms = 4000) => push(m, 'success', ms),
    error: (m, ms = 7000) => push(m, 'error', ms),
    info: (m, ms = 4000) => push(m, 'info', ms),
  };
}
