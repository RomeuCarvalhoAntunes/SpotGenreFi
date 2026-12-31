// Registros reais renderizados como texto, sem inserir HTML dos serviços.
const clock = new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo', hour: '2-digit', minute: '2-digit', second: '2-digit' });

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

function filterLogs(log, filter) {
  const selected = filter?.value || 'all';
  let count = 0;
  log.querySelectorAll('.query-log-line').forEach(row => {
    row.hidden = selected !== 'all' && row.dataset.logProvider !== selected;
    if (!row.hidden) count++;
  });
  const label = document.querySelector('[data-log-visible-count]');
  if (label) label.textContent = `${count} ${count === 1 ? 'registro' : 'registros'}`;
  const empty = log.querySelector('.query-log-empty');
  if (empty) {
    empty.hidden = count > 0;
    empty.textContent = selected === 'all' ? 'As consultas aparecerão aqui quando o enriquecimento começar.' : 'Nenhum registro deste serviço na lista atual.';
  }
}

function updateServiceFilter(log, events, names) {
  const filter = document.querySelector('[data-log-service-filter]');
  if (!filter) return;
  const selected = filter.value || 'all';
  const services = new Map(events.map(event => [event.provider || 'system', names[event.provider] || event.provider || 'Sistema']));
  // O histórico é limitado: manter o filtro mesmo se seus eventos saírem da lista.
  if (selected !== 'all' && !services.has(selected)) services.set(selected, filter.selectedOptions[0]?.textContent || selected);
  const options = [new Option('Todos os serviços', 'all'), ...[...services].sort((a, b) => a[1].localeCompare(b[1], 'pt-BR')).map(([value, name]) => new Option(name, value))];
  filter.replaceChildren(...options); filter.value = selected;
  if (!filter.dataset.connected) {
    filter.addEventListener('change', () => filterLogs(log, filter));
    filter.dataset.connected = '1';
  }
  filterLogs(log, filter);
}

export function renderQueryLog(log, events, names, states) {
  if (!log) return;
  const key = JSON.stringify(events);
  if (log.dataset.events === key) return;
  const nearBottom = log.scrollHeight - log.clientHeight - log.scrollTop < 60;
  const fragment = document.createDocumentFragment();
  for (const event of events) {
    const row = document.createElement('div'); row.className = 'query-log-line';
    row.dataset.logProvider = event.provider || 'system'; row.dataset.logState = event.state || '';
    const time = document.createElement('time');
    const timestamp = new Date(event.at);
    time.textContent = Number.isNaN(timestamp.getTime()) ? '—' : clock.format(timestamp);
    if (!Number.isNaN(timestamp.getTime())) time.dateTime = timestamp.toISOString();
    const provider = document.createElement('span'); provider.className = 'query-log-provider';
    provider.textContent = names[event.provider] || event.provider || 'Sistema';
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
  updateServiceFilter(log, events, names);
  if (nearBottom) log.scrollTop = log.scrollHeight;
}
