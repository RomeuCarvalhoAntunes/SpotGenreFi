const names = { title_language: 'Idioma do título · após erro', musicbrainz: 'MusicBrainz', listenbrainz: 'ListenBrainz', discogs: 'Discogs', lastfm: 'Last.fm', lrclib: 'LRCLIB', wikidata: 'Wikidata', wikidata_direct: 'Wikidata · identificadores', codex_language: 'Codex · pesquisa de idiomas', vagalume_language: 'Vagalume · scraping' };
names.lastfm = document.documentElement.dataset.lastfmMode === 'web' ? 'Last.fm · scraping' : 'Last.fm · API';
Object.assign(names, { genius_language: 'Genius · API · candidato', genius_web: 'Genius · scraping · conferir texto', primary_artist_language: 'Cantor principal · regra pessoal' });
const states = { cached: 'Dados salvos', start: 'Iniciando', request: 'Consultando', response: 'Resposta recebida', waiting: 'Aguardando limite', retry: 'Nova tentativa', fallback: 'Consultando contexto', done: 'Concluída', error: 'Falha', paused: 'Pausada', query: 'Pesquisando', primary_search: 'Fontes principais', expanded_search: 'Pesquisa web', verifying: 'Conferindo fonte', extracting: 'Analisando letra', source_error: 'Fonte indisponível', unverified: 'Evidência insuficiente' };
let languageRunId = null;
let importRunId = document.querySelector('[data-import-job]')?.dataset.importJob || null;
const collectionForm = document.querySelector('[data-analysis-source-form]');
function collectionChoices() {
  if (!collectionForm) return;
  const selected = collectionForm.querySelectorAll('input[name="providers"]:checked').length;
  const blocked = !selected || collectionForm.dataset.hasTracks !== '1';
  const button = collectionForm.querySelector('[data-collection-run]');
  button.dataset.blocked = blocked ? '1' : '0';
  button.disabled = blocked || document.querySelector('#session-panel')?.dataset.running === '1';
  collectionForm.querySelector('[data-no-collection-sources]').hidden = !!selected;
}
collectionForm?.addEventListener('change', collectionChoices);
collectionChoices();
const selectionForm = document.querySelector('#source-selection-form');
function sourceCount() {
  if (!selectionForm) return;
  const count = selectionForm.querySelectorAll('input[name="sources"]:checked:not(:disabled)').length;
  const mode = selectionForm.querySelector('[data-source-mode]').value;
  const message = mode === 'all' || mode === 'playlists' ? 'Todas as playlists disponíveis serão incluídas na importação.' : 'A seleção inclui as origens ocultas pela busca.';
  document.querySelector('[data-source-selection-count]').textContent = `${count} playlists/curtidas selecionadas. ${message}`;
}
document.querySelectorAll('[data-select-sources]').forEach((button) => button.addEventListener('click', () => {
  if (selectionForm) selectionForm.querySelector('[data-source-mode]').value = button.dataset.selectSources === 'none' ? 'selected' : button.dataset.selectSources;
  selectionForm?.querySelectorAll('input[name="sources"]:not(:disabled)').forEach((input) => {
    if (button.dataset.selectSources === 'playlists') { if (input.value !== 'liked') input.checked = true; }
    else input.checked = button.dataset.selectSources === 'all';
  });
  sourceCount();
}));
selectionForm?.addEventListener('change', (event) => { if (event.target.matches('input[name="sources"]')) selectionForm.querySelector('[data-source-mode]').value = 'selected'; sourceCount(); });
sourceCount();
document.querySelector('[data-source-search]')?.addEventListener('input', (event) => {
  const clean = (text) => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  document.querySelectorAll('[data-source-card]').forEach((card) => { card.hidden = !clean(card.dataset.sourceName).includes(clean(event.target.value)); });
});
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
    const session = document.querySelector('#session-panel'); if (session) { session.hidden = !flow.session.visible; session.dataset.running = busy ? '1' : '0'; }
    const sessionTitle = document.querySelector('[data-analysis-session-title]'); if (sessionTitle) sessionTitle.textContent = busy ? 'Sessão em andamento' : 'Última sessão';
    const quota = document.querySelector('[data-analysis-quota]'); if (quota) quota.hidden = !flow.session.quota_paused;
    const results = document.querySelector('[data-analysis-results]'); if (results) results.href = flow.session.language_task ? '/languages' : '/enrichment';
    const resume = document.querySelector('[data-analysis-resume]'); if (resume) { resume.hidden = !flow.session.can_resume; resume.querySelector('button').dataset.blocked = flow.session.can_resume ? '0' : '1'; }
    const live = document.querySelector('[data-analysis-live]'); if (live) live.hidden = !busy;
    if (collectionForm) { collectionForm.dataset.hasTracks = Number(collectionForm.dataset.wizardCount) > 0 ? '1' : '0'; collectionChoices(); }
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
  const log = document.querySelector('#query-log');
  if (log) {
    const nearBottom = log.scrollHeight - log.clientHeight - log.scrollTop < 60;
    const lines = (execution.events || []).map((item) => `${item.at.slice(11, 19)} [${names[item.provider] || item.provider}] ${item.title} · ${states[item.state] || item.state} · ${item.message}`).join('\n');
    if (log.textContent !== lines) { log.textContent = lines; if (nearBottom) log.scrollTop = log.scrollHeight; }
  }
});


const sourceNext = document.querySelector('[data-source-next]');
const sourcePicker = document.querySelector('[data-source-picker]');
const sourceConfirm = document.querySelector('[data-source-confirm]');
sourceNext?.addEventListener('click', () => {
  const chosen = [...selectionForm.querySelectorAll('input[name="sources"]:checked:not(:disabled)')];
  if (!chosen.length) { document.querySelector('[data-source-selection-count]').textContent = 'Selecione ao menos uma playlist ou as músicas curtidas.'; return; }
  document.querySelector('[data-source-confirm-count]').textContent = `${chosen.length} origens serão importadas. Músicas repetidas entre playlists entram uma vez no catálogo.`;
  const list = document.querySelector('[data-source-confirm-list]');
  list.replaceChildren(...chosen.map(input => { const li = document.createElement('li'); li.textContent = input.closest('[data-source-card]').querySelector('h2').textContent; return li; }));
  sourcePicker.hidden = true; sourceConfirm.hidden = false; sourceConfirm.scrollIntoView({ block: 'start' });
});
document.querySelector('[data-source-back]')?.addEventListener('click', () => { sourceConfirm.hidden = true; sourcePicker.hidden = false; sourcePicker.scrollIntoView({ block: 'start' }); });
selectionForm?.addEventListener('submit', event => { if (sourceConfirm?.hidden) { event.preventDefault(); sourceNext?.click(); } });


const draftForm = document.querySelector('[data-genre-draft-form]');
function countDraftGenres() {
  if (!draftForm) return;
  const count = draftForm.querySelectorAll('input[name="genre_ids"]:checked:not(:disabled)').length;
  draftForm.querySelector('[data-draft-genres-count]').textContent = `${count} gêneros selecionados.`;
  const submit = draftForm.querySelector('[data-draft-submit]');
  submit.dataset.blocked = count ? '0' : '1';
  submit.disabled = !count || submit.dataset.busy === '1';
}
draftForm?.addEventListener('change', countDraftGenres);
document.querySelectorAll('[data-draft-genres]').forEach(button => button.addEventListener('click', () => {
  draftForm.querySelectorAll('input[name="genre_ids"]:not(:disabled)').forEach(input => { input.checked = button.dataset.draftGenres === 'all'; });
  countDraftGenres();
}));
document.addEventListener('genrefi:progress', event => {
  const submit = draftForm?.querySelector('[data-draft-submit]');
  if (submit) { submit.dataset.busy = event.detail.review_available ? '0' : '1'; countDraftGenres(); }
});
countDraftGenres();
