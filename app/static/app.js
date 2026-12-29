import { fetchSite, readJson, checkResponse, errorMessage, createError } from './errors.mjs';

const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
const themeButton = document.querySelector('#theme-toggle');
themeButton?.addEventListener('click', () => {
  const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('genrefi-theme', theme); } catch { /* Preferência limitada à sessão. */ }
});

document.querySelector('#select-all')?.addEventListener('change', (event) => {
  document.querySelectorAll('input[name="uris"]:not(:disabled)').forEach((input) => {
    input.checked = event.target.checked;
  });
});

const statusNames = { running: 'Em andamento', done: 'Concluído', interrupted: 'Interrompido', stopped: 'Parado' };
let polling = false;
async function refreshProgress() {
  if (polling || document.hidden) return;
  polling = true;
  try {
    const response = await fetchSite(document.querySelector('[data-analysis-home]') ? '/api/progress?analysis=1' : '/api/progress', { headers: { Accept: 'application/json' } });
    await checkResponse(response, 'application/json');
    const data = await readJson(response);
    document.querySelector('#connection-notice')?.remove();
    document.querySelector('#global-job')?.removeAttribute('title');
    if (data.connected === false && document.body.dataset.connected === '1') {
      location.replace('/');
      return;
    }
    const unhandled = document.dispatchEvent(new CustomEvent('genrefi:progress', { detail: data, cancelable: true }));
    if (unhandled) document.querySelectorAll('[data-stat]').forEach((element) => {
      element.textContent = data[element.dataset.stat]?.toLocaleString('pt-BR') ?? '—';
    });
    for (const [id, count] of Object.entries(data.counts)) {
      document.querySelectorAll('[data-genre-count]').forEach((element) => {
        if (element.dataset.genreCount === id) element.textContent = count.accepted;
      });
      const pending = document.querySelector(`[data-genre-pending="${CSS.escape(id)}"]`);
      if (pending) pending.textContent = count.suggested;
      const recent = document.querySelector(`[data-genre-new="${CSS.escape(id)}"]`);
      if (recent) recent.textContent = count.new;
      const bar = document.querySelector(`[data-genre-bar="${CSS.escape(id)}"]`);
      if (bar) { bar.value = count.accepted; bar.max = data.total || 1; }
    }
    if (data.job) {
      const job = data.job;
      for (const [id, value] of Object.entries({
        'job-message': job.message, 'job-stage': job.stage, 'job-state': statusNames[job.state] || job.state,
        'job-count': job.total ? `${job.processed} de ${job.total}` : job.stage,
      })) {
        const element = document.getElementById(id);
        if (element) element.textContent = value;
      }
      const progress = document.getElementById('job-progress');
      if (progress) {
        if (job.state === 'running' && !job.total) progress.removeAttribute('value');
        else { progress.max = job.total || 1; progress.value = job.processed; }
      }
    }
    const global = document.getElementById('global-job');
    if (global) global.textContent = data.busy ? 'Processando sua biblioteca' : 'Pronto para uma nova sessão';
    document.querySelectorAll('[data-idle]').forEach((button) => {
      const action = button.form?.getAttribute('action') || '';
      const requiresConnection = action === '/jobs/import' || action.startsWith('/preview/') || action === '/settings/refresh-playlists';
      button.disabled = data.busy || button.dataset.blocked === '1' || (requiresConnection && document.body.dataset.connected !== '1');
    });
    document.querySelectorAll('[data-review]').forEach((button) => {
      button.disabled = !data.review_available || button.dataset.blocked === '1';
    });
  } catch (error) {
    const global = document.getElementById('global-job');
    if (global) { global.textContent = 'Sem atualização do painel'; global.title = errorMessage(error); }
    let notice = document.querySelector('#connection-notice');
    if (!notice) { notice = createError('', 'Painel sem atualização'); notice.id = 'connection-notice'; notice.setAttribute('role', 'status'); document.querySelector('#main')?.prepend(notice); }
    notice.querySelector('p').textContent = errorMessage(error) + ' Os números exibidos são da última atualização. A conexão será tentada novamente automaticamente.';
  } finally {
    polling = false;
  }
}
setInterval(refreshProgress, document.querySelector('#job-progress') ? 2500 : 5000);
refreshProgress();
