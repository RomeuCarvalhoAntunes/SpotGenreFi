function duration(seconds) {
  const minutes = Math.max(1, Math.ceil(seconds / 60));
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60), rest = minutes % 60;
  return `${hours} h${rest ? ` ${rest} min` : ''}`;
}

export function updateQueueEstimate(label, estimate, busy = false, state = '') {
  if (!label) return;
  label.hidden = !estimate;
  if (!estimate) return;
  label.title = 'Previsão aproximada pelo histórico local, considerando dados salvos, consultas em paralelo, lotes e limites dos serviços. Esperas, falhas e mudanças nos serviços podem alterar a duração.';
  let text;
  if (!estimate) text = busy ? 'Preparando a previsão da fila…' : 'Selecione músicas para estimar a duração.';
  else if (estimate.paused.length) text = 'Previsão suspensa: há fontes pausadas.';
  else if (estimate.missing.length) text = 'Histórico insuficiente para prever a fila completa.';
  else if (['stopped', 'interrupted'].includes(state)) text = 'Sessão interrompida. A previsão será recalculada ao iniciar novamente.';
  else if (!estimate.high_seconds) text = busy ? 'Finalizando a fila…' : state === 'done' ? 'Fila encerrada.' : 'Nenhuma consulta pendente na seleção.';
  else {
    const low = duration(estimate.low_seconds), high = duration(estimate.high_seconds);
    text = `${busy ? 'Tempo restante estimado' : 'Tempo estimado'}: ${low === high ? `cerca de ${high}` : `${low} a ${high}`}.`;
    if (estimate.limited_history) text += ' Histórico ainda limitado.';
  }
  if (label.textContent !== text) label.textContent = text;
}
