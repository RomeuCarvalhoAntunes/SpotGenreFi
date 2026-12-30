// Primeira etapa: seleção e conferência, sem iniciar enriquecimento.
const root = document.querySelector('[data-analysis-selection]');
if (root) {
  const sourceForm = document.querySelector('#source-selection-form');
  const next = document.querySelector('[data-selection-next]');
  const confirmation = root.querySelector('[data-selection-confirm]');
  const confirmButton = root.querySelector('[data-selection-submit]');
  let mode = '', confirming = false, submitting = false;
  let playlistChoice = [];
  sourceForm?.querySelectorAll('input[name="sources"]').forEach(input => { input.checked = false; });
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
    const query = clean(search?.value || '');
    let visible = 0;
    root.querySelectorAll('[data-source-card]').forEach(card => {
      card.hidden = !clean(card.dataset.sourceName).includes(query);
      if (!card.hidden) visible++;
      const owner = card.querySelector('[data-playlist-owner-label]');
      if (owner) owner.hidden = false;
    });
    const empty = root.querySelector('[data-source-no-results]'); if (empty) empty.hidden = visible > 0;
  }
  const checkedSources = () => [...(sourceForm?.querySelectorAll('input[name="sources"]:checked:not(:disabled)') || [])];

  function renderContext(externalSources) {
    const externalCount = externalSources.length;
    const playlistMode = mode === 'whole' || mode === 'playlists';
    root.querySelectorAll('[data-playlist-selection-context]').forEach(element => {
      element.hidden = !playlistMode;
    });
    const followedLabel = `${externalCount} ${externalCount === 1 ? 'playlist seguida' : 'playlists seguidas'}`;
    const message = mode === 'whole'
      ? (externalCount ? 'Muitas faixas novas podem aumentar bastante o tempo de enriquecimento. Os dados já encontrados serão reutilizados.' : 'Serão consideradas suas músicas curtidas e as playlists disponíveis na sua conta.')
      : `${followedLabel} na seleção. Dados já encontrados serão reutilizados.`;
    for (const warning of root.querySelectorAll('[data-selection-warning]')) {
      const place = warning.dataset.selectionWarning;
      const active = place === 'confirm' ? playlistMode && confirming : mode === place;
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
    if (!valid) return 'Marque ao menos uma playlist ou suas curtidas.';
    return confirming ? 'Confira e confirme para continuar.' : 'Sua seleção está pronta para conferir.';
  }

  function sync() {
    root.dataset.selectionActive = mode ? 'true' : 'false';
    const sources = checkedSources();
    const bulk = root.querySelector('[data-selection-bulk]');
    if (bulk) bulk.textContent = sources.length ? 'Limpar seleção' : 'Selecionar todas';
    const external = sources.filter(input => inputGroup(input) === 'external');
    const countLabel = root.querySelector('[data-source-selection-count]');
    const countText = !sources.length ? 'Clique em uma playlist para selecionar.' : `${sources.length} ${sources.length === 1 ? 'selecionada' : 'selecionadas'}`;
    if (countLabel && countLabel.textContent !== countText) countLabel.textContent = countText;
    renderContext(external);
    const valid = mode === 'whole' || (mode === 'playlists' && checkedSources().length > 0);
    next.dataset.blocked = valid && root.dataset.connected === '1' && !submitting ? '0' : '1';
    next.disabled = next.dataset.blocked === '1' || root.dataset.busy === '1';
    next.setAttribute('aria-busy', String(submitting));
    const hint = root.ownerDocument.querySelector('[data-selection-action-hint]');
    const hintText = actionHint(valid);
    if (hint && hint.textContent !== hintText) hint.textContent = hintText;
    const nextLabel = next.querySelector('[data-selection-next-label]');
    nextLabel.textContent = 'Próximo';
    confirmButton.disabled = next.disabled || !confirming;
    confirmButton.textContent = submitting ? 'Importando…' : 'Importar e continuar';
    confirmButton.setAttribute('aria-busy', String(submitting));
    root.querySelectorAll('[data-selection-dismiss]').forEach(button => { button.disabled = submitting; });
  }

  root.querySelectorAll('[data-selection-mode]').forEach(button => button.addEventListener('click', () => {
    if (mode === 'playlists') playlistChoice = checkedSources().map(input => input.value);
    mode = button.dataset.selectionMode;
    root.querySelectorAll('[data-selection-mode]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    root.querySelectorAll('[data-selection-pane]').forEach(pane => { pane.hidden = pane.dataset.selectionPane !== mode; });
    if (sourceForm) {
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
  search?.addEventListener('input', filterSources);
  // Enter na busca não pode importar antes da conferência.
  sourceForm?.addEventListener('submit', event => {
    if (!submitting || !confirming) event.preventDefault();
  });
  root.querySelector('[data-followed-select]')?.addEventListener('change', event => {
    setFollowedPreference(event.currentTarget.value === 'include');
    // Antes da primeira seleção, configura o próximo "Selecionar todas".
    // Depois, inclui/remove as seguidas imediatamente, sem tocar nas próprias.
    if (sourceSelectionStarted || !includeFollowed) setFollowedSelection(includeFollowed);
    sync();
  });
  root.querySelectorAll('[data-selection-bulk]').forEach(button => button.addEventListener('click', () => {
    const clearing = checkedSources().length > 0;
    sourceForm.querySelectorAll('input[name="sources"]:not(:disabled)').forEach(input => {
      if (clearing) input.checked = false;
      else {
        input.checked = inputGroup(input) === 'personal' || (includeFollowed && inputGroup(input) === 'external');
      }
    });
    if (clearing) {
      sourceSelectionStarted = false;
      setFollowedPreference(false);
    } else {
      sourceSelectionStarted = true;
    }
    sourceForm.querySelector('[data-source-mode]').value = 'selected';
    sync();
    button.focus();
  }));

  next.addEventListener('click', () => {
    if (next.disabled || confirmation.open) return;
    const sources = checkedSources();
    const playlists = sources.filter(input => input.value !== 'liked');
    const followed = sources.filter(input => inputGroup(input) === 'external');
    const liked = sources.some(input => input.value === 'liked');
    root.querySelector('[data-selection-confirm-scope]').textContent = mode === 'whole' ? 'Biblioteca toda' : 'Sua seleção';
    const count = `${playlists.length} ${playlists.length === 1 ? 'playlist' : 'playlists'}`;
    root.querySelector('[data-selection-confirm-count]').textContent = liked ? (playlists.length ? `${count} e músicas curtidas` : 'Músicas curtidas') : count;
    const totals = sources.map(input => {
      const value = input.closest('[data-source-card]').dataset.sourceTotal;
      return /^\d+$/.test(value) && Number.isSafeInteger(Number(value)) ? Number(value) : null;
    });
    const known = totals.filter(value => value !== null);
    const missing = totals.length - known.length;
    const total = known.reduce((sum, value) => sum + value, 0);
    const formatted = new Intl.NumberFormat('pt-BR').format(total);
    const totalLabel = !known.length ? 'Quantidade de músicas indisponível' : `${missing ? 'Pelo menos ' : ''}${formatted} ${total === 1 ? 'música' : 'músicas'}`;
    const totalHelp = `${missing ? `${missing} ${missing === 1 ? 'origem ainda sem contagem' : 'origens ainda sem contagem'}. ` : ''}Soma das playlists e curtidas selecionadas. Faixas presentes em mais de uma origem são contadas novamente.`;
    root.querySelector('[data-selection-confirm-total]').textContent = !known.length ? '—' : `${missing ? '≥ ' : ''}${formatted}`;
    const totalIndicator = root.querySelector('[data-selection-total-indicator]');
    totalIndicator.setAttribute('aria-label', totalLabel);
    totalIndicator.title = `${totalLabel}. ${totalHelp}`;
    root.querySelector('[data-selection-confirm-total-help]').textContent = totalHelp;
    const warning = root.querySelector('[data-selection-confirm-followed]');
    warning.hidden = !followed.length;
    warning.textContent = `${followed.length} ${followed.length === 1 ? 'playlist seguida incluída' : 'playlists seguidas incluídas'}. Isso pode aumentar o tempo de enriquecimento.`;
    const rows = sources.map(input => {
      const source = input.closest('[data-source-card]');
      const li = document.createElement('li');
      const cover = source.querySelector('.playlist-choice-cover').cloneNode(true);
      cover.className = 'selection-confirm-cover';
      if (cover.tagName === 'IMG') { cover.width = 36; cover.height = 36; cover.loading = 'lazy'; }
      const copy = document.createElement('div');
      const name = document.createElement('strong'); name.textContent = source.querySelector('h2').textContent;
      const meta = document.createElement('span'); meta.textContent = [...source.querySelectorAll('.playlist-choice-meta > span')].map(item => item.textContent.trim()).join(' · ');
      copy.append(name, meta); li.append(cover, copy); return li;
    });
    root.querySelector('[data-selection-confirm-list]').replaceChildren(...rows);
    confirming = true;
    sync();
    confirmation.showModal();
    confirmation.querySelector('.selection-confirmation-body').scrollTop = 0;
  });
  confirmButton.addEventListener('click', () => {
    if (!confirming || confirmButton.disabled || !confirmation.open) return;
    submitting = true; sync();
    sourceForm.requestSubmit();
  });
  root.querySelectorAll('[data-selection-dismiss]').forEach(button => button.addEventListener('click', () => {
    if (!submitting) confirmation.close();
  }));
  confirmation.addEventListener('cancel', event => { if (submitting) event.preventDefault(); });
  confirmation.addEventListener('close', () => {
    confirming = false;
    sync();
    next.focus({ preventScroll: true });
  });
  confirmation.addEventListener('click', event => {
    if (event.target !== confirmation || submitting) return;
    const rect = confirmation.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) confirmation.close();
  });
  document.addEventListener('genrefi:progress', event => { root.dataset.busy = event.detail.busy ? '1' : '0'; sync(); });
  if (sourceForm) filterSources();
  sync();
}
