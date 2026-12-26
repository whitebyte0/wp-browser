import { createApp } from 'vue';
import { AppShell } from './components/AppShell.js';

const app = createApp(AppShell);

app.config.errorHandler = (err, _instance, info) => {
  console.error(`[wp-browser] ${info}`, err);
};

app.mount('#app');
