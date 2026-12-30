// Registros reais renderizados como texto, sem inserir HTML dos serviços.
export function renderQueryLog(log, events, names, states) {
  if (!log) return;
  const key = JSON.stringify(events);
  if (log.dataset.events === key) return;
  const nearBottom = log.scrollHeight - log.clientHeight - log.scrollTop < 60;
  const fragment = document.createDocumentFragment();
  for (const event of events) {
    const row = document.createElement('div'); row.className = 'query-log-line';
    row.dataset.logProvider = event.provider || ''; row.dataset.logState = event.state || '';
    const time = document.createElement('time'); time.textContent = String(event.at || '').slice(11, 19);
    const provider = document.createElement('span'); provider.className = 'query-log-provider';
    provider.textContent = names[event.provider] || event.provider || 'Sistema';
    const message = document.createElement('span'); message.className = 'query-log-message';
    message.textContent = [event.title, states[event.state] || event.state, event.message].filter(Boolean).join(' · ');
    row.append(time, provider, message); fragment.append(row);
  }
  if (!events.length) {
    const empty = document.createElement('p'); empty.className = 'query-log-empty';
    empty.textContent = 'Nenhuma consulta registrada nesta sessão.'; fragment.append(empty);
  }
  log.replaceChildren(fragment); log.dataset.events = key;
  if (nearBottom) log.scrollTop = log.scrollHeight;
}
