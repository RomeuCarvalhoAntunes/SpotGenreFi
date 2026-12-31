// Registros reais renderizados como texto, sem inserir HTML dos serviços.
const clock = new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo', hour: '2-digit', minute: '2-digit', second: '2-digit' });

function httpStatus(event) {
  const recorded = Number(event.http_status);
  if (Number.isInteger(recorded) && recorded >= 100 && recorded <= 599) return recorded;
  const match = String(event.message || '').match(/\bHTTP(?:\/\d(?:\.\d)?)?[\s:]+([1-5]\d{2})\b/i);
  return match ? Number(match[1]) : null;
}

function friendlyMessage(event) {
  const text = String(event.message || '');
  if (/HTTP\s*403|403 Forbidden/i.test(text)) return 'O serviço recusou o acesso a esta consulta (HTTP 403).';
  if (/HTTP\s*429|429 Too Many Requests/i.test(text)) return 'O limite de consultas deste serviço foi atingido (HTTP 429).';
  if (/HTTP\s*503|503 Service Unavailable/i.test(text) && event.provider === 'musicbrainz') return 'O MusicBrainz respondeu 503: o serviço está ocupado ou limitando consultas. A disponibilidade pode variar entre requisições.';
  if (/HTTP\s*503|503 Service Unavailable/i.test(text)) return 'O serviço está temporariamente indisponível (HTTP 503).';
  if (/timed?\s*out|timeout/i.test(text)) return 'O serviço demorou demais para responder a esta consulta.';
  if (/^(?:GET|POST)\s+https?:/i.test(text)) return 'Enviando uma consulta ao serviço.';
  if (/Scraping Genius.*GET /i.test(text)) return 'Consultando a página pública da música no Genius por scraping.';
  if (/Scraping.*página de (recording|release|artist)/i.test(text)) {
    const scope = text.match(/página de (recording|release|artist)/i)[1].toLowerCase();
    const subject = { recording: 'faixa', release: 'álbum', artist: 'artista' }[scope];
    return `Consultando a página pública de ${subject} no Last.fm por scraping.`;
  }
  return text;
}

const LEVELS = {
  S: { label: 'Sucesso', help: 'Consulta concluída ou dados salvos reutilizados. Não significa necessariamente que houve correspondência.' },
  E: { label: 'Erro', help: 'A consulta registrou uma falha.' },
  V: { label: 'Verbose', help: 'Andamento, espera e detalhes da consulta.' },
};

function eventLevel(event) {
  if (['error', 'source_error'].includes(event.state)) return 'E';
  if (['done', 'cached'].includes(event.state)) return 'S';
  return 'V';
}

function filterLogs(log) {
  const selected = document.querySelector('[data-log-service-filter]')?.value || 'all';
  const level = document.querySelector('[data-log-level-filter]')?.value || 'all';
  let count = 0;
  log.querySelectorAll('.query-log-line').forEach(row => {
    row.hidden = (selected !== 'all' && row.dataset.logProvider !== selected) || (level !== 'all' && row.dataset.logLevel !== level);
    if (!row.hidden) count++;
  });
  const label = document.querySelector('[data-log-visible-count]');
  if (label) label.textContent = `${count} ${count === 1 ? 'registro' : 'registros'}`;
  const empty = log.querySelector('.query-log-empty');
  if (empty) {
    empty.hidden = count > 0;
    empty.textContent = log.querySelector('.query-log-line') ? 'Nenhum registro com estes filtros na janela dos últimos 200 eventos.' : 'As consultas aparecerão aqui quando o enriquecimento começar.';
  }
  const info = document.querySelector('[data-log-filter-info]');
  if (info) {
    const counter = log.providerCounters?.[selected];
    if (selected === 'all') info.textContent = 'Últimos 200 eventos. S: sucesso · E: erro · V: andamento e detalhes.';
    else if (counter) info.textContent = `Nesta sessão: ${counter.done || 0} músicas processadas · ${counter.cached || 0} com dados salvos reutilizados · ${counter.errors || 0} falhas. O histórico recente pode não conter os eventos anteriores desta fonte.`;
    else if ([...log.querySelectorAll('.query-log-line')].some(row => row.dataset.logProvider === selected)) info.textContent = 'Este serviço tem eventos recentes nesta sessão, sem um contador próprio por música.';
    else info.textContent = 'Esta fonte não tem uma fila própria nesta sessão. Pode ser usada em outra etapa ou como apoio de outra fonte; isso não significa que houve uma consulta agora.';
  }
}

function updateServiceFilter(log, events, names, counters) {
  const filter = document.querySelector('[data-log-service-filter]');
  if (!filter) return;
  const selected = filter.value || 'all';
  const catalog = { spotify: 'Spotify', ...JSON.parse(log.dataset.logCatalog || '{}'), ...names };
  const services = new Map(Object.entries(catalog));
  events.forEach(event => { if (event.provider) services.set(event.provider, catalog[event.provider] || event.provider); });
  if (events.some(event => !event.provider)) services.set('system', 'Sistema');
  const optionKey = JSON.stringify([[...services], Object.keys(counters).sort()]);
  if (filter.dataset.optionsKey !== optionKey && document.activeElement !== filter) {
    const options = [new Option('Todos os serviços', 'all')];
    for (const [title, entries] of [
      ['Nesta sessão', [...services].filter(([key]) => key in counters)],
      ['Outras etapas e ferramentas', [...services].filter(([key]) => !(key in counters))],
    ]) {
      if (!entries.length) continue;
      const group = document.createElement('optgroup'); group.label = title;
      entries.sort((a, b) => a[1].localeCompare(b[1], 'pt-BR')).forEach(([value, name]) => group.append(new Option(name, value)));
      options.push(group);
    }
    filter.replaceChildren(...options); filter.value = services.has(selected) || selected === 'all' ? selected : 'all';
    filter.dataset.optionsKey = optionKey;
  }
  log.providerCounters = counters;
  for (const control of [filter, document.querySelector('[data-log-level-filter]')].filter(Boolean)) {
    if (!control.dataset.connected) {
      control.addEventListener('change', () => filterLogs(log)); control.dataset.connected = '1';
    }
  }
  filterLogs(log);
}

export function renderQueryLog(log, events, names, states, counters = {}) {
  if (!log) return;
  const key = JSON.stringify([events, counters]);
  if (log.dataset.events === key) return;
  const nearBottom = log.scrollHeight - log.clientHeight - log.scrollTop < 60;
  const fragment = document.createDocumentFragment();
  for (const event of events) {
    const row = document.createElement('div'); row.className = 'query-log-line';
    row.dataset.logProvider = event.provider || 'system'; row.dataset.logState = event.state || '';
    const level = eventLevel(event); row.dataset.logLevel = level;
    const time = document.createElement('time');
    const timestamp = new Date(event.at);
    time.textContent = Number.isNaN(timestamp.getTime()) ? '—' : clock.format(timestamp);
    if (!Number.isNaN(timestamp.getTime())) time.dateTime = timestamp.toISOString();
    const provider = document.createElement('span'); provider.className = 'query-log-provider';
    const providerName = document.createElement('span'); providerName.textContent = names[event.provider] || event.provider || 'Sistema';
    const badge = document.createElement('span'); badge.className = 'query-log-level'; badge.textContent = level;
    badge.title = `${level} · ${LEVELS[level].label}: ${LEVELS[level].help}`;
    badge.setAttribute('aria-label', `${level} · ${LEVELS[level].label}`);
    provider.append(providerName, badge);
    if (level === 'E') {
      const code = httpStatus(event);
      const status = document.createElement('span'); status.className = 'query-log-http';
      status.textContent = code ? `HTTP ${code}` : 'Sem código HTTP';
      status.title = code ? 'Código HTTP registrado nesta falha.' : 'Este registro não possui um código HTTP informado; nenhum código foi presumido.';
      provider.append(status);
    }
    const content = document.createElement('div'); content.className = 'query-log-message';
    const heading = document.createElement('div'); heading.className = 'query-log-heading';
    const title = document.createElement('strong'); title.textContent = event.title || 'Consulta do serviço';
    const state = document.createElement('span'); state.className = 'query-log-state';
    state.textContent = states[event.state] || event.state || 'Atualização';
    heading.append(title, state); content.append(heading);
    const description = document.createElement('p'); description.textContent = friendlyMessage(event);
    if (description.textContent) content.append(description);
    if (description.textContent !== String(event.message || '')) {
      const details = document.createElement('details');
      const summary = document.createElement('summary'); summary.textContent = 'Detalhes técnicos';
      const raw = document.createElement('p'); raw.textContent = event.message || '';
      details.append(summary, raw); content.append(details);
    }
    row.append(time, provider, content); fragment.append(row);
  }
  const empty = document.createElement('p'); empty.className = 'query-log-empty'; empty.hidden = !!events.length;
  fragment.append(empty);
  // Preserva detalhes expandidos enquanto chegam novos eventos.
  const expanded = new Set([...log.querySelectorAll('.query-log-line:has(details[open])')].map(row => row.dataset.eventKey));
  [...fragment.querySelectorAll('.query-log-line')].forEach((row, index) => {
    row.dataset.eventKey = JSON.stringify(events[index]);
    if (expanded.has(row.dataset.eventKey)) row.querySelector('details')?.setAttribute('open', '');
  });
  log.replaceChildren(fragment); log.dataset.events = key;
  updateServiceFilter(log, events, names, counters);
  if (nearBottom) log.scrollTop = log.scrollHeight;
}
