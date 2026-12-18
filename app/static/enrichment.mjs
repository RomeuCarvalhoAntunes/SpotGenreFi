const root = document.querySelector('[data-enrichment-columns]');
if (root) {
  const presets = JSON.parse(root.dataset.presets);
  const choices = [...root.querySelectorAll('[data-column-choice]')];
  const allowed = new Set(choices.map((item) => item.dataset.columnChoice));
  const key = 'genrefi.enrichment.columns.v1';
  let selected = new Set(presets.summary.columns);
  try {
    const stored = JSON.parse(localStorage.getItem(key));
    if (Array.isArray(stored)) selected = new Set(stored.filter((name) => allowed.has(name)));
  } catch { /* Preferências indisponíveis não impedem a leitura. */ }
  function apply() {
    selected.add('title');
    root.querySelectorAll('[data-data-column]').forEach((item) => { item.hidden = !selected.has(item.dataset.dataColumn); });
    choices.forEach((item) => { item.checked = selected.has(item.dataset.columnChoice); });
    root.querySelectorAll('[data-column-preset]').forEach((item) => {
      const fields = presets[item.dataset.columnPreset].columns;
      item.setAttribute('aria-pressed', String(fields.length === selected.size && fields.every((name) => selected.has(name))));
    });
    root.querySelector('[data-column-count]').textContent = `${selected.size} de ${allowed.size} campos visíveis. Abra uma música para ver todos os campos e suas origens.`;
    try { localStorage.setItem(key, JSON.stringify([...selected])); } catch { /* Mantém a seleção apenas nesta página. */ }
  }
  choices.forEach((item) => item.addEventListener('change', () => {
    if (item.checked) selected.add(item.dataset.columnChoice); else selected.delete(item.dataset.columnChoice);
    apply();
  }));
  root.querySelectorAll('[data-column-preset]').forEach((item) => item.addEventListener('click', () => { selected = new Set(presets[item.dataset.columnPreset].columns); apply(); }));
  apply();
}
