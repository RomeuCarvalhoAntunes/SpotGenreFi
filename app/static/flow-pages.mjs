const languageForm = document.querySelector('[data-language-action]');
function languageAction() {
  if (!languageForm) return;
  const busy = languageForm.dataset.busy === '1', job = languageForm.dataset.stopJob;
  const stopping = busy && languageForm.dataset.stopping === '1';
  const button = languageForm.querySelector('[data-language-submit]');
  languageForm.action = busy && job ? `/jobs/${encodeURIComponent(job)}/stop` : '/languages/run';
  button.disabled = languageForm.dataset.submitting === '1' || (busy ? !job || stopping : Number(languageForm.dataset.pending) === 0);
  button.textContent = busy ? stopping ? 'Parando…' : job ? 'Parar busca de idiomas' : 'Aguarde a execução atual' : 'Buscar idiomas pendentes';
  button.classList.toggle('workflow-stop', busy && !!job);
  button.setAttribute('aria-busy', String(stopping));
  languageForm.querySelectorAll('input[name="title_fallback"]').forEach(input => { input.disabled = busy; });
}
languageForm?.addEventListener('submit', event => {
  const button = languageForm.querySelector('[data-language-submit]');
  if (button.disabled) { event.preventDefault(); return; }
  languageForm.dataset.submitting = '1'; button.disabled = true;
  button.textContent = languageForm.dataset.busy === '1' ? 'Parando…' : 'Iniciando…';
});
window.addEventListener('pageshow', () => { if (languageForm) { delete languageForm.dataset.submitting; languageAction(); } });
document.addEventListener('genrefi:progress', event => {
  if (!languageForm) return;
  const { busy, job, execution = {} } = event.detail;
  languageForm.dataset.busy = busy ? '1' : '0';
  languageForm.dataset.stopJob = busy && execution.language_task === 'search' && job?.state === 'running' ? job.id : '';
  languageForm.dataset.stopping = execution.stop_requested ? '1' : '0';
  languageAction();
});
languageAction();

const genreSearch = document.querySelector('[data-genre-search]');
const genreKind = document.querySelector('[data-genre-kind]');
function filterGenres() {
  const query = (genreSearch?.value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const kind = genreKind?.value || 'active';
  let visible = 0;
  document.querySelectorAll('[data-genre-item]').forEach(item => {
    const name = item.dataset.genreName.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    const allowed = kind === 'all' || (kind === 'archived' ? item.dataset.archived === '1' : item.dataset.archived !== '1');
    item.hidden = !allowed || !name.includes(query); if (!item.hidden) visible++;
  });
  const empty = document.querySelector('[data-genres-empty]'); if (empty) empty.hidden = visible > 0;
}
genreSearch?.addEventListener('input', filterGenres); genreKind?.addEventListener('change', filterGenres);
if (genreSearch) filterGenres();

// Atualiza pendências após uma confirmação feita no popup, mantendo o mesmo filtro.
let reviewChanged = false;
document.addEventListener('genrefi:record-updated', event => {
  if (document.querySelector('[data-review-page], [data-language-page]') && event.detail.path.startsWith('/track/')) reviewChanged = true;
});
document.querySelector('#detail-dialog')?.addEventListener('close', () => {
  if (reviewChanged) location.reload();
});
