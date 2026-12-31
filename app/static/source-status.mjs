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

export function updateSourceStatus(card, health, execution = {}) {
  if (!card) return;
  for (const row of card.querySelectorAll('[data-source-status]')) {
    const id = row.dataset.sourceStatus;
    const value = health?.find(item => item.id === id) || fromEvents(id, execution.events || []);
    const state = states[value.state] || states.unknown;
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
  }
}
