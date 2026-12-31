const states = {
  working: { marker: '✓', label: 'Funcionando' },
  intermittent: { marker: 'I', label: 'Intermitente' },
  error: { marker: 'E', label: 'Erro' },
  unknown: { marker: '—', label: 'Sem consulta recente' },
};
const clock = new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo', hour: '2-digit', minute: '2-digit' });

// Compatibilidade com sessões iniciadas antes da atualização do backend.
function fromEvents(id, events) {
  const providers = id === 'wikidata' ? ['wikidata', 'wikidata_direct'] : [id];
  const cutoff = Date.now() - 60 * 60 * 1000;
  const observations = events.filter(event => providers.includes(event.provider) && Date.parse(event.at) >= cutoff).flatMap(event => {
    if (['error', 'source_error'].includes(event.state)) return [{ at: event.at, ok: false }];
    const code = String(event.message || '').match(/HTTP\s*(\d{3})/i);
    if (event.state === 'response' && code) return [{ at: event.at, ok: Number(code[1]) >= 200 && Number(code[1]) < 400 }];
    return [];
  }).slice(-20);
  const good = observations.some(item => item.ok), bad = observations.some(item => !item.ok);
  return { id, state: good && bad ? 'intermittent' : good ? 'working' : bad ? 'error' : 'unknown', last_at: observations.at(-1)?.at, samples: observations.length };
}

function observationReason(id, value, counter) {
  if (value.state === 'working') return 'O serviço respondeu com sucesso nas consultas observadas. Isso não garante que haverá dados para todas as músicas.';
  if (value.state === 'intermittent') return 'Há respostas bem-sucedidas e falhas recentes. A fonte está intermitente, sem indicação de queda total.';
  if (value.state === 'error') return 'As consultas observadas registraram falhas. Os logs mostram as mensagens e os códigos HTTP disponíveis.';
  if (counter?.cached) return 'Esta sessão reutilizou dados salvos desta fonte. Isso evita consultas repetidas, mas não permite confirmar a disponibilidade atual.';
  if (id === 'spotify') return 'O Spotify é usado na importação. O enriquecimento trabalha com os dados já importados, sem consultar o Spotify novamente a cada música.';
  if (id === 'genius_language') return 'A API pode apoiar o scraping do Genius sem ter uma fila própria. A falta de registro separado não comprova que ela deixou de ser usada.';
  if (['vagalume_language', 'wikidata', 'codex_language'].includes(id)) return 'Esta integração participa da etapa de idiomas. A sessão atual pode não precisar consultá-la nesta etapa.';
  if (id === 'spotify_id_language') return 'Este índice é uma alternativa opcional de resgate, fora da fila automática principal.';
  if (counter?.done) return 'Há operações concluídas nesta sessão, mas nenhuma resposta HTTP disponível na janela recente do status.';
  return 'Não há observações recentes suficientes. Isso não indica, por si só, que a integração está fora do ar.';
}

function updateServiceDetails(row, dialog) {
  const value = row.serviceStatus || { state: 'unknown', samples: 0 };
  const counter = row.serviceCounter;
  dialog.dataset.state = value.state;
  dialog.querySelector('[data-service-detail-marker]').textContent = states[value.state]?.marker || '—';
  dialog.querySelector('[data-service-detail-state]').textContent = states[value.state]?.label || states.unknown.label;
  dialog.querySelector('[data-service-detail-reason]').textContent = observationReason(row.dataset.sourceStatus, value, counter);
  for (const key of ['done', 'cached', 'errors']) {
    const item = dialog.querySelector(`[data-service-detail-${key}]`);
    item.textContent = counter ? new Intl.NumberFormat('pt-BR').format(counter[key] || 0) : '—';
    item.dataset.hasErrors = key === 'errors' && counter?.errors > 0 ? '1' : '0';
  }
  const note = dialog.querySelector('[data-service-detail-counts]');
  note.hidden = !!counter; note.textContent = 'Esta integração não possui um contador próprio nesta sessão.';
  dialog.querySelector('[data-service-detail-at]').textContent = value.last_at ? `Última resposta observada às ${clock.format(new Date(value.last_at))}` : 'Sem resposta observada na janela recente';
}

let detailsOrigin = null;
const serviceDialog = document.querySelector('[data-service-detail-dialog]');
serviceDialog?.addEventListener('close', () => detailsOrigin?.focus({ preventScroll: true }));
serviceDialog?.addEventListener('click', event => {
  if (event.target !== serviceDialog) return;
  const rect = serviceDialog.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) serviceDialog.close();
});
document.addEventListener('click', event => {
  const button = event.target.closest('[data-service-details]');
  if (button && serviceDialog) {
    const row = button.closest('[data-source-status]') || [...document.querySelectorAll('[data-source-status]')].find(item => item.dataset.sourceStatus === button.dataset.serviceDetails);
    if (!row) return;
    detailsOrigin = button; serviceDialog.dataset.source = row.dataset.sourceStatus;
    serviceDialog.querySelector('#service-detail-title').textContent = row.querySelector('strong').textContent;
    serviceDialog.querySelector('[data-service-detail-content]').replaceChildren(row.querySelector('template').content.cloneNode(true));
    updateServiceDetails(row, serviceDialog);
    serviceDialog.showModal(); serviceDialog.querySelector('.service-detail-body').scrollTop = 0;
  }
  if (event.target.closest('[data-service-detail-close]')) serviceDialog?.close();
  if (event.target.closest('[data-service-detail-logs]') && serviceDialog) {
    const id = serviceDialog.dataset.source;
    serviceDialog.close();
    const logs = document.querySelector('[data-enrichment-logs]');
    const filter = document.querySelector('[data-log-service-filter]');
    if (logs && filter) {
      logs.open = true; filter.value = id;
      const level = document.querySelector('[data-log-level-filter]'); if (level) level.value = 'all';
      filter.dispatchEvent(new Event('change', { bubbles: true }));
      requestAnimationFrame(() => { filter.focus({ preventScroll: true }); logs.scrollIntoView({ block: 'start', behavior: 'smooth' }); });
    }
  }
});

export function updateSourceStatus(card, health, execution = {}) {
  if (!card) return;
  for (const row of card.querySelectorAll('[data-source-status]')) {
    const id = row.dataset.sourceStatus;
    const value = health?.find(item => item.id === id) || fromEvents(id, execution.events || []);
    const state = states[value.state] || states.unknown;
    row.serviceStatus = value; row.serviceCounter = execution.providers?.[id];
    row.dataset.state = value.state;
    row.querySelector('[data-source-status-marker]').textContent = state.marker;
    const label = row.querySelector('[data-source-status-label]');
    if (label.textContent !== state.label) label.textContent = state.label;
    const time = row.querySelector('[data-source-status-at]');
    const timestamp = new Date(value.last_at || '');
    time.textContent = Number.isNaN(timestamp.getTime()) ? '' : clock.format(timestamp);
    if (!Number.isNaN(timestamp.getTime())) time.dateTime = timestamp.toISOString();
    else time.removeAttribute('datetime');
    row.title = value.samples ? `${value.samples} observações recentes; último registro ${time.textContent}. Estado observado nas consultas, sem sondagens adicionais.` : 'Não há consulta recente para avaliar a disponibilidade deste serviço.';
    if (serviceDialog?.open && serviceDialog.dataset.source === id) updateServiceDetails(row, serviceDialog);
  }
}
