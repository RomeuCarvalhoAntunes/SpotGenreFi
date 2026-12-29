// Primeira etapa: seleção e conferência, sem iniciar enriquecimento.
const root = document.querySelector('[data-analysis-selection]');
if (root) {
  const sourceForm = document.querySelector('#source-selection-form');
  const trackForm = document.querySelector('#individual-track-selection');
  const next = document.querySelector('[data-selection-next]');
  const back = document.querySelector('[data-selection-back]');
  const selected = new Map();
  let mode = '', confirming = false, submitting = false;
  let playlistChoice = [];
  sourceForm?.querySelectorAll('input[name="sources"]').forEach(input => { input.checked = false; });
  let sourceGroup = 'personal';
  const search = root.querySelector('[data-source-search]');
  const clean = text => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const inputGroup = input => input.closest('[data-source-card]').dataset.sourceGroup;
  let includeFollowed = false;
  let sourceSelectionStarted = false;
  function setFollowedPreference(include) {
    includeFollowed = include;
    const control = root.querySelector('[data-followed-select]');
    if (control) control.value = include ? 'include' : 'exclude';
  }
  function setFollowedSelection(include) {
    sourceForm.querySelectorAll('input[name="sources"]:not(:disabled)').forEach(input => {
      if (inputGroup(input) === 'external') input.checked = include;
    });
    // Sempre enviar as marcações reais, sem expandir para todas no servidor.
    sourceForm.querySelector('[data-source-mode]').value = 'selected';
  }
  function updateBulkControls() {
    const explicitFollowed = sourceGroup === 'external';
    const option = root.querySelector('[data-include-followed-option]');
    const help = root.querySelector('[data-include-followed-help]');
    if (option) option.hidden = explicitFollowed;
    if (help) help.hidden = explicitFollowed;
    const bulk = root.querySelector('[data-selection-bulk="all"]');
    if (bulk) bulk.textContent = explicitFollowed ? 'Selecionar seguidas' : 'Selecionar todas';
  }
  function renderFollowedNames(warning, inputs) {
    const key = JSON.stringify(inputs.map(input => input.value));
    if (warning.dataset.playlists === key) return;
    warning.dataset.playlists = key;
    const rows = inputs.map(input => {
      const li = document.createElement('li');
      const link = document.createElement('a');
      link.href = `/library/source/${encodeURIComponent(input.value)}?selection_only=true`;
      link.dataset.modalUrl = link.href;
      const row = input.closest('[data-source-card]');
      const name = row.querySelector('h2').textContent;
      const cover = row.querySelector('img.playlist-choice-cover');
      const thumbnail = cover ? cover.cloneNode(false) : document.createElement('span');
      thumbnail.className = 'selection-advisory-cover';
      if (cover) { thumbnail.width = 32; thumbnail.height = 32; thumbnail.alt = ''; thumbnail.loading = 'lazy'; }
      else { const icon = row.querySelector('.playlist-choice-placeholder svg'); if (icon) thumbnail.append(icon.cloneNode(true)); thumbnail.setAttribute('aria-hidden', 'true'); }
      const label = document.createElement('span'); label.textContent = name;
      link.append(thumbnail, label);
      link.setAttribute('aria-label', `Ver músicas de ${name}`);
      li.append(link); return li;
    });
    warning.querySelector('[data-warning-playlists]').replaceChildren(...rows.slice(0, 5));
    warning.querySelector('[data-warning-playlists-rest]').replaceChildren(...rows.slice(5));
    const more = warning.querySelector('[data-warning-more]');
    more.hidden = rows.length <= 5; more.open = false;
    warning.querySelector('[data-warning-more-label]').textContent = `Ver mais ${Math.max(0, rows.length - 5)} playlists seguidas`;
  }

  function filterSources() {
    const group = sourceGroup;
    const query = clean(search?.value || '');
    let visible = 0;
    root.querySelectorAll('[data-source-card]').forEach(card => {
      card.hidden = !(group === 'all' || card.dataset.sourceGroup === group) || !clean(card.dataset.sourceName).includes(query);
      if (!card.hidden) visible++;
      const owner = card.querySelector('[data-playlist-owner-label]');
      if (owner) owner.hidden = group !== 'all';
    });
    const empty = root.querySelector('[data-source-no-results]'); if (empty) empty.hidden = visible > 0;
  }
  const checkedSources = () => [...(sourceForm?.querySelectorAll('input[name="sources"]:checked:not(:disabled)') || [])];

  function renderContext(externalSources) {
    const externalCount = externalSources.length;
    const playlistMode = mode === 'whole' || mode === 'playlists';
    root.querySelectorAll('[data-playlist-selection-context]').forEach(element => {
      element.hidden = !playlistMode || confirming;
    });
    const followedLabel = `${externalCount} ${externalCount === 1 ? 'playlist seguida' : 'playlists seguidas'}`;
    const message = mode === 'whole'
      ? (externalCount ? 'Muitas faixas novas podem aumentar bastante o tempo de enriquecimento. Os dados já encontrados serão reutilizados.' : 'Serão consideradas suas músicas curtidas e as playlists disponíveis na sua conta.')
      : `${followedLabel} na seleção. Dados já encontrados serão reutilizados.`;
    for (const warning of root.querySelectorAll('[data-selection-warning]')) {
      const place = warning.dataset.selectionWarning;
      const active = place === 'confirm' ? playlistMode && confirming : mode === place && !confirming;
      const visible = active && (externalCount > 0 || place === 'whole');
      warning.hidden = !visible;
      warning.dataset.tone = externalCount ? 'warning' : 'info';
      const heading = warning.querySelector('[data-warning-title]');
      const headingText = place === 'whole' ? (externalCount ? `${followedLabel} também ${externalCount === 1 ? 'será incluída' : 'serão incluídas'}` : 'Biblioteca toda selecionada') : 'As playlists seguidas podem aumentar bastante o tempo.';
      if (heading.textContent !== headingText) heading.textContent = headingText;
      const detail = warning.querySelector('[data-warning-message]');
      const text = visible ? message : '';
      if (detail.textContent !== text) detail.textContent = text;
      if (visible) renderFollowedNames(warning, externalSources);
    }
  }

  function actionHint(valid) {
    if (submitting) return 'Salvando sua seleção…';
    if (root.dataset.busy === '1') return 'Aguarde a sessão atual terminar.';
    if (!mode) return 'Escolha uma opção para continuar.';
    if (!valid) return mode === 'tracks' ? 'Selecione ao menos uma música.' : 'Marque ao menos uma playlist ou suas curtidas.';
    return confirming ? 'Confira e confirme para continuar.' : 'Sua seleção está pronta para conferir.';
  }

  function sync() {
    root.dataset.selectionActive = mode ? 'true' : 'false';
    const sources = checkedSources();
    const clear = root.querySelector('[data-selection-bulk="none"]');
    if (clear) clear.hidden = sources.length === 0;
    const external = sources.filter(input => inputGroup(input) === 'external');
    updateBulkControls();
    const countLabel = root.querySelector('[data-source-selection-count]');
    const countText = !sources.length ? 'Clique em uma playlist para selecionar.' : `${sources.length} ${sources.length === 1 ? 'selecionada' : 'selecionadas'}`;
    if (countLabel && countLabel.textContent !== countText) countLabel.textContent = countText;
    renderContext(external);
    const valid = mode === 'whole' || (mode === 'playlists' && checkedSources().length > 0) || (mode === 'tracks' && selected.size > 0);
    next.dataset.blocked = valid && root.dataset.connected === '1' && !submitting ? '0' : '1';
    next.disabled = next.dataset.blocked === '1' || root.dataset.busy === '1';
    next.setAttribute('aria-busy', String(submitting));
    const hint = root.ownerDocument.querySelector('[data-selection-action-hint]');
    const hintText = actionHint(valid);
    if (hint && hint.textContent !== hintText) hint.textContent = hintText;
    const nextLabel = next.querySelector('[data-selection-next-label]');
    nextLabel.textContent = submitting ? 'Continuando…' : confirming ? (mode === 'tracks' ? 'Confirmar e continuar' : 'Importar e continuar') : 'Próximo';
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
    if (sourceForm && mode !== 'tracks') {
      sourceForm.querySelector('[data-source-mode]').value = mode === 'whole' ? 'all' : 'selected';
      sourceForm.querySelectorAll('input[name="sources"]:not(:disabled)').forEach(input => { input.checked = mode === 'whole' || playlistChoice.includes(input.value); });
      sourceForm.dispatchEvent(new Event('change', { bubbles: true }));
    }
    sync();
  }));
  sourceForm?.addEventListener('change', event => {
    if (event.target.matches('input[name="sources"]')) {
      sourceSelectionStarted = true;
      sourceForm.querySelector('[data-source-mode]').value = 'selected';
      if (inputGroup(event.target) === 'external') {
        setFollowedPreference(checkedSources().some(input => inputGroup(input) === 'external'));
      }
    }
    sync();
  });
  root.querySelectorAll('[data-source-group-choice]').forEach(button => button.addEventListener('click', () => {
    sourceGroup = button.dataset.sourceGroupChoice;
    root.querySelectorAll('[data-source-group-choice]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    updateBulkControls();
    filterSources();
  }));
  search?.addEventListener('input', filterSources);
  // Enter na busca não pode importar antes da conferência.
  [sourceForm, trackForm].filter(Boolean).forEach(form => form.addEventListener('submit', event => {
    if (!submitting || !confirming) event.preventDefault();
  }));
  root.querySelector('[data-followed-select]')?.addEventListener('change', event => {
    setFollowedPreference(event.currentTarget.value === 'include');
    // Antes da primeira seleção, configura o próximo "Selecionar todas".
    // Depois, inclui/remove as seguidas imediatamente, sem tocar nas próprias.
    if (sourceSelectionStarted || !includeFollowed) setFollowedSelection(includeFollowed);
    sync();
  });
  root.querySelectorAll('[data-selection-bulk]').forEach(button => button.addEventListener('click', () => {
    const group = sourceGroup;
    sourceForm.querySelectorAll('input[name="sources"]:not(:disabled)').forEach(input => {
      if (button.dataset.selectionBulk === 'none') input.checked = false;
      else if (group === 'external') {
        if (inputGroup(input) === 'external') input.checked = true;
      } else {
        input.checked = inputGroup(input) === 'personal' || (includeFollowed && inputGroup(input) === 'external');
      }
    });
    if (button.dataset.selectionBulk === 'none') {
      sourceSelectionStarted = false;
      setFollowedPreference(false);
    } else {
      sourceSelectionStarted = true;
      if (group === 'external') setFollowedPreference(true);
    }
    sourceForm.querySelector('[data-source-mode]').value = 'selected';
    sync();
    if (button.dataset.selectionBulk === 'none') root.querySelector('[data-selection-bulk="all"]').focus();
  }));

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
  if (sourceForm) filterSources();
  sync();
}
