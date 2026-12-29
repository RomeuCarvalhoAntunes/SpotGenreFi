// Primeira etapa: seleção e conferência, sem iniciar enriquecimento.
const root = document.querySelector('[data-analysis-selection]');
if (root) {
  const sourceForm = document.querySelector('#source-selection-form');
  const trackForm = document.querySelector('#individual-track-selection');
  const next = document.querySelector('[data-selection-next]');
  const back = document.querySelector('[data-selection-back]');
  const selected = new Map();
  let mode = '', confirming = false, submitting = false;
  let playlistChoice = [...(sourceForm?.querySelectorAll('input[name="sources"]:checked:not(:disabled)') || [])].map(input => input.value);
  const checkedSources = () => [...(sourceForm?.querySelectorAll('input[name="sources"]:checked:not(:disabled)') || [])];

  function sync() {
    const valid = mode === 'whole' || (mode === 'playlists' && checkedSources().length > 0) || (mode === 'tracks' && selected.size > 0);
    next.dataset.blocked = valid && root.dataset.connected === '1' && !submitting ? '0' : '1';
    next.disabled = next.dataset.blocked === '1' || root.dataset.busy === '1';
    next.textContent = submitting ? 'Continuando…' : confirming ? (mode === 'tracks' ? 'Confirmar e continuar' : 'Importar e continuar') : 'Próximo';
    back.hidden = !confirming;
    back.disabled = submitting;
    root.querySelector('[data-selection-track-count]').textContent = `${selected.size} músicas selecionadas.`;
    const preview = root.querySelector('[data-selection-track-preview]');
    preview.replaceChildren(...[...selected.values()].slice(0, 5).map(track => {
      const li = document.createElement('li'); li.textContent = `${track.title} · ${track.artist}`; return li;
    }));
    document.querySelectorAll('[data-picker-selection-count]').forEach(el => { el.textContent = `${selected.size} músicas selecionadas no total.`; });
  }

  root.querySelectorAll('[data-selection-mode]').forEach(button => button.addEventListener('click', () => {
    if (mode === 'playlists') playlistChoice = checkedSources().map(input => input.value);
    mode = button.dataset.selectionMode;
    root.querySelectorAll('[data-selection-mode]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    root.querySelectorAll('[data-selection-pane]').forEach(pane => { pane.hidden = pane.dataset.selectionPane !== mode; });
    root.querySelector('[data-selection-empty]').hidden = true;
    if (sourceForm && mode !== 'tracks') {
      sourceForm.querySelector('[data-source-mode]').value = mode === 'whole' ? 'all' : 'selected';
      sourceForm.querySelectorAll('input[name="sources"]:not(:disabled)').forEach(input => { input.checked = mode === 'whole' || playlistChoice.includes(input.value); });
      sourceForm.dispatchEvent(new Event('change', { bubbles: true }));
    }
    sync();
  }));
  sourceForm?.addEventListener('change', sync);
  // Enter na busca não pode importar antes da conferência.
  [sourceForm, trackForm].filter(Boolean).forEach(form => form.addEventListener('submit', event => {
    if (!submitting || !confirming) event.preventDefault();
  }));
  root.querySelectorAll('[data-select-sources]').forEach(button => button.addEventListener('click', sync));

  document.addEventListener('change', event => {
    const input = event.target.closest('[data-picker-track]');
    if (!input) return;
    if (input.checked) selected.set(input.value, { title: input.dataset.title, artist: input.dataset.artist });
    else selected.delete(input.value);
    sync();
  });
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-pick-tracks-page]');
    if (!button) return;
    document.querySelectorAll('[data-picker-track]').forEach(input => {
      input.checked = button.dataset.pickTracksPage === 'all';
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
  });
  document.addEventListener('genrefi:modal-installed', () => {
    document.querySelectorAll('[data-picker-track]').forEach(input => { input.checked = selected.has(input.value); });
    sync();
  });

  next.addEventListener('click', () => {
    if (next.disabled) return;
    if (confirming) {
      if (mode === 'tracks') {
        const inputs = root.querySelector('[data-selection-track-inputs]');
        inputs.replaceChildren(...[...selected.keys()].map(uri => {
          const input = document.createElement('input'); input.type = 'hidden'; input.name = 'uris'; input.value = uri; return input;
        }));
      }
      submitting = true; sync();
      (mode === 'tracks' ? trackForm : sourceForm).requestSubmit();
      return;
    }
    const names = mode === 'tracks' ? [...selected.values()].map(t => `${t.title} · ${t.artist}`) : checkedSources().map(input => input.closest('[data-source-card]').querySelector('h2').textContent);
    root.querySelector('[data-selection-confirm-count]').textContent = mode === 'whole' ? 'Todas as playlists disponíveis e as músicas curtidas serão importadas.' : mode === 'tracks' ? `${selected.size} músicas já importadas serão usadas nesta análise.` : `${names.length} playlists/curtidas serão importadas.`;
    const list = root.querySelector('[data-selection-confirm-list]');
    list.replaceChildren(...names.slice(0, 12).map(name => { const li = document.createElement('li'); li.textContent = name; return li; }));
    if (names.length > 12) { const li = document.createElement('li'); li.textContent = `E mais ${names.length - 12} itens selecionados.`; list.append(li); }
    root.querySelector('[data-selection-confirm-help]').textContent = mode === 'tracks' ? 'A seleção será salva. A busca de dados será iniciada por você na próxima etapa.' : 'Vamos importar as músicas sem alterar suas playlists do Spotify. A busca de tags, idiomas e datas fica para a próxima etapa.';
    confirming = true;
    root.querySelector('[data-selection-choose]').hidden = true;
    root.querySelector('[data-selection-confirm]').hidden = false;
    sync(); root.scrollIntoView({ block: 'start' });
  });
  back.addEventListener('click', () => {
    confirming = false;
    root.querySelector('[data-selection-choose]').hidden = false;
    root.querySelector('[data-selection-confirm]').hidden = true;
    sync();
  });
  document.addEventListener('genrefi:progress', event => { root.dataset.busy = event.detail.busy ? '1' : '0'; sync(); });
  sync();
}
