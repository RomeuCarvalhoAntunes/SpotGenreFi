import { updateSourceStatus } from './source-status.mjs';
import { updateQueueEstimate } from './queue-estimate.mjs';
import { renderQueryLog } from './query-log.mjs';
const names = { title_language: 'Idioma do título · após erro', musicbrainz: 'MusicBrainz', listenbrainz: 'ListenBrainz', discogs: 'Discogs', lastfm: 'Last.fm', lrclib: 'LRCLIB', wikidata: 'Wikidata', wikidata_direct: 'Wikidata · identificadores', codex_language: 'Codex · pesquisa de idiomas', vagalume_language: 'Vagalume · scraping' };
names.lastfm = document.documentElement.dataset.lastfmMode === 'web' ? 'Last.fm · scraping' : 'Last.fm · API';
Object.assign(names, { genius_language: 'Genius · API · candidato', genius_web: 'Genius · scraping · conferir texto', primary_artist_language: 'Cantor principal · regra pessoal' });
const states = { cached: 'Dados salvos', start: 'Iniciando', request: 'Consultando', response: 'Resposta recebida', waiting: 'Aguardando limite', retry: 'Nova tentativa', fallback: 'Consultando contexto', done: 'Concluída', error: 'Falha', paused: 'Pausada', query: 'Pesquisando', primary_search: 'Fontes principais', expanded_search: 'Pesquisa web', verifying: 'Conferindo fonte', extracting: 'Analisando letra', source_error: 'Fonte indisponível', unverified: 'Evidência insuficiente' };
const initialLog = document.querySelector('#query-log');
if (initialLog) renderQueryLog(initialLog, [...initialLog.querySelectorAll('[data-log-at]')].map(row => ({
  at: row.dataset.logAt, provider: row.dataset.logProvider, state: row.dataset.logState,
  title: row.dataset.logTitle, message: row.dataset.logMessage, http_status: row.dataset.logHttp,
})), names, states, JSON.parse(initialLog.dataset.logProviders || '{}'));
let languageRunId = null;
let importRunId = document.querySelector('[data-import-job]')?.dataset.importJob || null;
const estimateLabel = document.querySelector('[data-queue-estimate]');
if (estimateLabel) updateQueueEstimate(estimateLabel, JSON.parse(estimateLabel.dataset.queueEstimate), estimateLabel.dataset.queueBusy === '1');
const collectionForm = document.querySelector('[data-analysis-source-form]');
function collectionChoices() {
  if (!collectionForm) return;
  const busy = collectionForm.dataset.busy === '1';
  const stopping = busy && collectionForm.dataset.stopping === '1';
  const stopJob = collectionForm.dataset.stopJob;
  const button = collectionForm.querySelector('[data-collection-run]');
  collectionForm.action = busy && stopJob ? `/jobs/${encodeURIComponent(stopJob)}/stop` : '/jobs/classify';
  button.disabled = collectionForm.dataset.submitting === '1' || (busy ? !stopJob || stopping : collectionForm.dataset.hasTracks !== '1');
  button.textContent = busy ? stopping ? 'Parando…' : stopJob ? 'Parar enriquecimento' : 'Aguarde a execução atual' : 'Iniciar enriquecimento';
  button.classList.toggle('is-stop', busy && !!stopJob);
  button.setAttribute('aria-busy', String(stopping || collectionForm.dataset.submitting === '1'));
}
collectionForm?.addEventListener('change', collectionChoices);
collectionForm?.addEventListener('submit', event => {
  const button = collectionForm.querySelector('[data-collection-run]');
  if (button.disabled) { event.preventDefault(); return; }
  collectionForm.dataset.submitting = '1'; button.disabled = true;
  button.textContent = collectionForm.dataset.busy === '1' ? 'Parando…' : 'Iniciando…';
});
window.addEventListener('pageshow', () => { if (collectionForm) { delete collectionForm.dataset.submitting; collectionChoices(); } });
collectionChoices();
const allFiltered = document.querySelector('[data-select-filtered]');
allFiltered?.addEventListener('change', () => {
  document.querySelectorAll('input[name="uris"]:not(:disabled)').forEach((input) => { input.checked = allFiltered.checked; });
  const page = document.querySelector('#select-all'); if (page) page.checked = allFiltered.checked;
});
document.querySelector('#select-all')?.addEventListener('change', () => { if (allFiltered) allFiltered.checked = false; });
document.querySelectorAll('input[name="uris"]').forEach((input) => input.addEventListener('change', () => { if (allFiltered && !input.checked) allFiltered.checked = false; }));
function node(tag, value = '') { const item = document.createElement(tag); if (value) item.textContent = value; return item; }
function elapsed() {
  document.querySelectorAll('[data-consultation-started]').forEach((element) => {
    const seconds = Math.max(0, Math.round((Date.now() - Date.parse(element.dataset.consultationStarted)) / 1000));
    element.textContent = `${seconds}s`;
  });
  document.querySelectorAll('[data-provider-retry-at]').forEach((element) => {
    const seconds = Math.max(0, Math.ceil(Number(element.dataset.providerRetryAt) - Date.now() / 1000));
    element.textContent = seconds ? `Aguardando ${seconds}s` : 'Retomando consultas';
  });
}
setInterval(elapsed, 1000);
document.addEventListener('genrefi:progress', (event) => {
  const { job, execution = {}, busy } = event.detail;
  const flow = event.detail.analysis_flow;
  updateSourceStatus(document.querySelector('[data-source-status-card]'), event.detail.source_health, execution);
  if (estimateLabel && busy) updateQueueEstimate(estimateLabel, event.detail.queue_estimate, true);
  else if (estimateLabel && event.detail.queue_estimate) updateQueueEstimate(estimateLabel, event.detail.queue_estimate, false, job?.state);
  const language = event.detail.language_flow;
  if (document.querySelector('[data-analysis-home]')) {
    if (busy && job?.kind === 'import') importRunId = job.id;
    if (!busy && importRunId && job?.id === importRunId) { location.reload(); return; }
  }
  if (document.querySelector('[data-language-page]')) {
    if (busy && language?.visible) languageRunId = job?.id;
    if (!busy && languageRunId && job?.id === languageRunId) { location.reload(); return; }
  }
  const languagePanel = document.querySelector('[data-language-run]');
  if (languagePanel && language) {
    languagePanel.hidden = !language.visible;
    languagePanel.querySelector('[data-language-headline]').textContent = language.headline;
    languagePanel.querySelector('[data-language-result]').textContent = language.result;
    languagePanel.querySelector('[data-language-progress-label]').textContent = language.progress_label;
    const progress = languagePanel.querySelector('[data-language-progress]');
    progress.max = language.total_stages; progress.value = language.completed;
    const current = languagePanel.querySelector('[data-language-current]');
    current.hidden = !language.current;
    languagePanel.querySelector('[data-language-current-title]').textContent = language.current?.title || '';
    languagePanel.querySelector('[data-language-current-description]').textContent = language.current?.description || '';
    const activeList = languagePanel.querySelector('[data-language-active]');
    activeList.replaceChildren(...(language.active || []).map(task => {
      const li = node('li'); const link = node('a', task.title);
      link.href = `/music-details?uri=${encodeURIComponent(task.uri)}`; link.dataset.modalUrl = link.href;
      const detail = node('span', `${task.artists} · ${names[task.provider] || task.provider} · ${task.message || 'Iniciando consulta'}`);
      detail.className = 'table-secondary'; li.append(link, detail); return li;
    }));
    for (const stage of language.stages) {
      const item = languagePanel.querySelector(`[data-language-step="${stage.key}"]`);
      if (!item) continue;
      item.dataset.state = stage.state;
      if (stage.state === 'running') item.setAttribute('aria-current', 'step'); else item.removeAttribute('aria-current');
      item.querySelector('[data-language-step-status]').textContent = stage.state_label + (!['waiting','running'].includes(stage.state) ? ` · ${stage.changed} idiomas definidos` : '');
      item.querySelector('[data-language-step-reason]').textContent = stage.reason || '';
    }
    const generic = document.querySelector('[data-general-job-progress]'); if (generic) generic.hidden = language.visible;
  }
  if (flow) {
    document.querySelectorAll('[data-analysis-metric]').forEach(element => { element.textContent = flow.summary[element.dataset.analysisMetric]?.toLocaleString('pt-BR') ?? '—'; });
    const coverage = document.querySelector('[data-analysis-coverage]'); if (coverage) coverage.textContent = `${flow.summary.coverage.toLocaleString('pt-BR')}%`;
    const nextTitle = document.querySelector('[data-analysis-next-title]'); if (nextTitle) nextTitle.textContent = flow.next.title;
    const nextDescription = document.querySelector('[data-analysis-next-description]'); if (nextDescription) nextDescription.textContent = flow.next.description;
    const nextLink = document.querySelector('[data-analysis-next-link]'); if (nextLink) { nextLink.textContent = flow.next.label; nextLink.href = flow.next.href; }
    const session = document.querySelector('#session-panel'); if (session) { if (!session.classList.contains('enrichment-card')) session.hidden = !flow.session.visible; session.dataset.running = busy ? '1' : '0'; }
    const sessionTitle = document.querySelector('[data-analysis-session-title]'); if (sessionTitle) sessionTitle.textContent = busy ? 'Em andamento' : job?.kind === 'import' ? 'Última importação' : 'Última sessão';
    const quota = document.querySelector('[data-analysis-quota]'); if (quota) quota.hidden = !flow.session.quota_paused;
    const results = document.querySelector('[data-analysis-results]'); if (results) results.href = flow.session.language_task ? '/languages' : '/enrichment';
    const resume = document.querySelector('[data-analysis-resume]'); if (resume) { resume.hidden = !flow.session.can_resume; resume.querySelector('button').dataset.blocked = flow.session.can_resume ? '0' : '1'; }
    const live = document.querySelector('[data-analysis-live]'); if (live) live.hidden = !busy;
    if (collectionForm) {
      collectionForm.dataset.hasTracks = Number(collectionForm.dataset.wizardCount) > 0 ? '1' : '0';
      collectionForm.dataset.busy = busy ? '1' : '0';
      collectionForm.dataset.stopJob = busy && flow.session.visible && job?.state === 'running' ? job.id : '';
      collectionForm.dataset.stopping = execution.stop_requested ? '1' : '0';
      collectionChoices();
    }
  }
  const titleResult = document.querySelector('[data-title-fallback-result]');
  if (titleResult) {
    titleResult.hidden = !execution.title_fallback_report;
    titleResult.textContent = execution.title_fallback_report ? `${execution.title_fallback_report.applied} idiomas inferidos pelo texto do título · regra pessoal · ${execution.title_fallback_report.applied_after_error || 0} após erro.` : '';
  }
  const workload = document.querySelector('#workload-summary');
  if (workload && execution.workload) {
    const { reused, pending, selected } = execution.workload;
    workload.textContent = `${reused} músicas com consultas concluídas preservadas; ${pending} com consultas pendentes de ${selected} selecionadas.`;
  }
  const report = document.querySelector('#analysis-report-link');
  if (report && job) {
    report.hidden = busy || job.state !== 'done' || !['import', 'classify'].includes(job.kind);
    report.href = `/analysis/report/${encodeURIComponent(job.id)}`;
    report.dataset.modalUrl = report.href;
  }
  const stop = document.querySelector('#stop-job-form');
  if (stop && job) {
    stop.hidden = !busy;
    stop.action = `/jobs/${encodeURIComponent(job.id)}/stop`;
    const button = stop.querySelector('button');
    button.disabled = !busy || job.state !== 'running' || execution.stop_requested;
    button.textContent = execution.stop_requested && busy ? 'Parando…' : 'Parar sessão';
  }
  const table = document.querySelector('#live-consultations');
  if (table) {
    const rows = Object.values(execution.active || {}).map((task) => {
      const row = node('tr'); const title = node('td'); const link = node('a', task.title);
      link.href = `/music-details?uri=${encodeURIComponent(task.uri)}`; link.dataset.modalUrl = link.href;
      title.append(link); row.append(title, node('td', task.artists), node('td', names[task.provider] || task.provider));
      const state = node('td', `${states[task.state] || 'Em andamento'} · `);
      const timer = node('span'); timer.dataset.consultationStarted = task.started_at; state.append(timer);
      if (task.message) state.append(node('span', task.message));
      state.lastChild?.classList?.add('table-secondary'); row.append(state); return row;
    });
    if (!rows.length) { const row = node('tr'); const cell = node('td', 'Sem consultas em andamento.'); cell.colSpan = 4; cell.className = 'empty'; row.append(cell); rows.push(row); }
    table.replaceChildren(...rows); elapsed();
  }
  for (const provider of new Set([...Object.keys(names), ...Object.keys(execution.providers || {})])) {
    const counter = execution.providers?.[provider];
    const providerRow = document.querySelector(`[data-provider-row="${provider}"]`);
    if (providerRow) providerRow.hidden = !counter;
    const label = document.querySelector(`[data-provider-state="${provider}"]`);
    if (label) {
      label.removeAttribute('data-provider-retry-at');
      label.textContent = counter?.state === 'paused' ? ['access_blocked', 'request_blocked'].includes(counter.outcome) ? 'Bloqueada pelo site' : 'Pausada' : counter?.state === 'done' ? 'Concluída' : busy && counter ? counter.state === 'ready' && !Object.values(execution.active || {}).some(task => task.provider === provider) ? 'Na fila' : 'Em andamento' : counter ? job?.state === 'done' ? 'Concluída' : 'Parada' : 'Não selecionada';
      if (busy && counter?.state === 'waiting' && counter.retry_at) { label.dataset.providerRetryAt = counter.retry_at; elapsed(); }
    }
    for (const key of ['done', 'errors', 'cached', 'skipped']) { const element = document.querySelector(`[data-provider-${key}="${provider}"]`); if (element) element.textContent = counter?.[key] || 0; }
    const reason = document.querySelector(`[data-provider-reason="${provider}"]`); if (reason) reason.textContent = counter?.reason || '';
    const form = document.querySelector(`[data-stop-provider="${provider}"]`);
    if (form && job) { form.action = `/jobs/${encodeURIComponent(job.id)}/sources/${provider}/stop`; form.querySelector('button').disabled = !busy || !counter || ['paused','done'].includes(counter.state); }
  }
  renderQueryLog(document.querySelector('#query-log'), execution.events || [], names, states, execution.providers || {});
});


const draftForm = document.querySelector('[data-genre-draft-form]');
function countDraftGenres() {
  if (!draftForm) return;
  const count = draftForm.querySelectorAll('input[name="genre_ids"]:checked:not(:disabled)').length;
  draftForm.querySelector('[data-draft-genres-count]').textContent = `${count} gêneros selecionados.`;
  const toggle = draftForm.querySelector('[data-draft-genres="toggle"]');
  if (toggle) toggle.textContent = count ? 'Limpar seleção' : 'Selecionar todos com músicas';
  const submit = draftForm.querySelector('[data-draft-submit]');
  submit.dataset.blocked = count ? '0' : '1';
  submit.disabled = !count || submit.dataset.busy === '1';
}
draftForm?.addEventListener('change', countDraftGenres);
document.querySelectorAll('[data-draft-genres]').forEach(button => button.addEventListener('click', () => {
  const selecting = button.dataset.draftGenres === 'all' || (button.dataset.draftGenres === 'toggle' && !draftForm.querySelector('input[name="genre_ids"]:checked:not(:disabled)'));
  draftForm.querySelectorAll('input[name="genre_ids"]:not(:disabled)').forEach(input => { input.checked = selecting; });
  countDraftGenres();
}));
document.addEventListener('genrefi:progress', event => {
  const submit = draftForm?.querySelector('[data-draft-submit]');
  if (submit) { submit.dataset.busy = event.detail.review_available ? '0' : '1'; countDraftGenres(); }
});
countDraftGenres();
