import { ref } from 'vue';

const STORAGE_KEY = 'wpb-theme';

function systemPrefersDark() {
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false;
}

function stored() {
  try { return localStorage.getItem(STORAGE_KEY); } catch { return null; }
}

/**
 * Theme follows the OS until the user overrides it, after which the explicit
 * choice wins in both directions and persists. index.html applies the stored
 * value before first paint so a dark reload never flashes light.
 */
const isDark = ref(stored() ? stored() === 'dark' : systemPrefersDark());

export function useTheme() {
  function apply(dark) {
    isDark.value = dark;
    document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
    try { localStorage.setItem(STORAGE_KEY, dark ? 'dark' : 'light'); } catch { /* private mode */ }
  }

  return { isDark, toggle: () => apply(!isDark.value), apply };
}
