import { fetchSite, readJson, checkResponse, errorMessage, createError, showErrorDetails } from './errors.mjs';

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
let connectionError = '';
const errorDetails = document.querySelector('#global-error-details');
errorDetails?.addEventListener('click', () => showErrorDetails(connectionError, 'Atualização do painel'));
function restoreLiveRegion() {
  const region = document.querySelector('[data-live-region]');
  if (region) {
    const error = region.querySelector('[data-live-error]');
    error.hidden = true; error.replaceChildren();
    region.querySelector('[data-live-data]').hidden = false;
    region.removeAttribute('data-state');
  }
  connectionError = '';
  if (errorDetails) errorDetails.hidden = true;
  document.querySelector('#global-job')?.removeAttribute('title');
}
async function refreshProgress() {
  if (polling || document.hidden) return;
  polling = true;
  try {
    const response = await fetchSite(document.querySelector('[data-analysis-home]') ? '/api/progress?analysis=1' : '/api/progress', { headers: { Accept: 'application/json' } });
    await checkResponse(response, 'application/json');
    const data = await readJson(response);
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
    restoreLiveRegion();
  } catch (error) {
    connectionError = errorMessage(error);
    const global = document.getElementById('global-job');
    if (global) global.textContent = 'Atualização indisponível';
    if (errorDetails) errorDetails.hidden = false;
    const region = document.querySelector('[data-live-region]');
    if (region) {
      const slot = region.querySelector('[data-live-error]');
      const existing = slot.querySelector('.site-status');
      if (!existing || existing.dataset.message !== connectionError) {
        const notice = createError('Os dados atuais não estão disponíveis. A atualização será tentada novamente automaticamente.', 'Não foi possível atualizar os indicadores', {
          details: connectionError,
          retry: refreshProgress,
        });
        notice.dataset.message = connectionError;
        notice.setAttribute('role', 'status');
        slot.replaceChildren(notice);
      }
      region.querySelector('[data-live-data]').hidden = true;
      slot.hidden = false; region.dataset.state = 'error';
    }
  } finally {
    polling = false;
  }
}
setInterval(refreshProgress, document.querySelector('#job-progress') ? 2500 : 5000);
refreshProgress();
