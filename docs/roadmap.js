/* Leitura e filtros do estado já gravado no HTML; nenhuma informação sai do navegador. */
(() => {
  const rows = [...document.querySelectorAll('tr[data-task]')];
  const total = rows.length;
  const counts = Object.fromEntries(['done', 'ready', 'pending', 'blocked'].map(status => [
    status, rows.filter(row => row.querySelector('.tracking')?.dataset.status === status).length
  ]));
  const dates = rows.map(row => row.querySelector('.tracking')?.dataset.updated || '').filter(Boolean).sort();
  const date = dates.at(-1);
  if (date) document.getElementById('last-updated').textContent =
    'Última atualização: ' + new Date(date + 'T12:00:00').toLocaleDateString('pt-BR');
  const percent = total ? Math.round(counts.done / total * 100) : 0;
  document.getElementById('progress-summary').innerHTML =
    '<strong>' + counts.done + ' de ' + total + ' tarefas concluídas (' + percent + '%)</strong>' +
    '<div class="progress-track" role="progressbar" aria-valuenow="' + counts.done +
    '" aria-valuemin="0" aria-valuemax="' + total + '" aria-label="Tarefas concluídas">' +
    '<div class="progress-fill" style="width:' + percent + '%"></div></div>' +
    '<span class="small">' + counts.ready + ' prontas para validar · ' + counts.pending +
    ' pendentes · ' + counts.blocked + ' bloqueadas</span>';
  document.querySelectorAll('button[data-filter]').forEach(button => button.addEventListener('click', () => {
    const filter = button.dataset.filter;
    rows.forEach(row => row.hidden = filter !== 'all' && row.querySelector('.tracking')?.dataset.status !== filter);
    document.querySelectorAll('button[data-filter]').forEach(other =>
      other.setAttribute('aria-pressed', String(other === button)));
  }));
  document.querySelectorAll('article.stage-detail').forEach(stage => {
    const stageRows = [...stage.querySelectorAll('tr[data-task]')];
    const complete = stageRows.length > 0 && stageRows.every(row => row.querySelector('.tracking')?.dataset.status === 'done');
    const started = stageRows.some(row => ['done', 'ready'].includes(row.querySelector('.tracking')?.dataset.status));
    const label = complete ? 'Concluído' : started ? 'Em andamento' : 'Aguardando';
    const className = complete ? 'done' : started ? 'work' : 'wait';
    [stage.querySelector('.stage-head .status'), document.querySelector('.road-card[href="#' + stage.id + '"] .status')]
      .filter(Boolean).forEach(chip => { chip.className = 'status ' + className; chip.textContent = label; });
  });
})();
