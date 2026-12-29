// O documento JSON é compartilhado com o motor local e com a sincronização.
const editor = document.querySelector('#rule-editor');
if (editor) {
  const form = document.querySelector('#playlist-form');
  const output = document.querySelector('#rules-json');
  const exclusions = document.querySelector('#exclusion-editor');
  const sortEditor = document.querySelector('#sort-editor');
  const limit = document.querySelector('#playlist-limit');
  const deduplicate = document.querySelector('#playlist-deduplicate');
  const genres = [...document.querySelectorAll('#rule-options span')].map((item) => ({
    id: item.dataset.id, name: item.dataset.name, sub: item.dataset.sub === '1',
  }));
  const languageOptions = Object.entries(JSON.parse(editor.dataset.languages));
  const sources = JSON.parse(editor.dataset.sources);
  const sortFields = Object.entries(JSON.parse(editor.dataset.sortFields));
  const initial = JSON.parse(editor.dataset.initial);
  const root = initial.mode ? initial : { ...initial, mode: 'all', children: [{ field: initial.field, value: initial.value, ...(initial.op ? { op: initial.op } : {}) }] };
  delete root.field; delete root.value; delete root.op;
  const exclude = root.exclude?.mode ? root.exclude : { mode: 'any', children: root.exclude ? [root.exclude] : [] };
  let order = root.sort || [{ field: 'release_date', direction: 'desc' }];
  let customized = Boolean(root.sort);
  limit.value = root.limit || '';
  deduplicate.value = root.deduplicate || 'uri';
  if (exclude.children?.length || exclude.field) document.querySelector('.builder-exclusions').open = true;

  function element(tag, text, className) {
    const item = document.createElement(tag);
    if (text) item.textContent = text;
    if (className) item.className = className;
    return item;
  }
  function select(options, value, label, change) {
    const input = element('select');
    input.setAttribute('aria-label', label);
    if (!options.some(([key]) => String(key) === String(value))) options = [...options, [value, 'Valor salvo indisponível']];
    options.forEach(([key, text]) => { const option = element('option', text); option.value = key; input.append(option); });
    input.value = value;
    input.addEventListener('change', () => change(input.value));
    return input;
  }
  function button(text, className, callback) {
    const item = element('button', text, className);
    item.type = 'button'; item.addEventListener('click', callback); return item;
  }
  const fields = [['genre', 'Gênero'], ['subgenre', 'Subgênero'], ['language', 'Idioma'], ['year', 'Ano de lançamento'], ['source', 'Playlist de origem / curtidas'], ['liked', 'Nas músicas curtidas'], ['title', 'Nome da música'], ['artist', 'Artista da faixa'], ['album', 'Álbum'], ['duration', 'Duração em minutos'], ['status', 'Classificação']];
  function defaults(field) {
    if (field === 'year') return [2000, 2010];
    if (field === 'duration') return [0, 5];
    if (field === 'language') return 'pt-BR';
    if (field === 'liked') return true;
    if (field === 'source') return sources[0]?.[0] || '';
    if (field === 'status') return 'confirmed';
    if (['title', 'artist', 'album'].includes(field)) return '';
    return genres.find((item) => field !== 'subgenre' || item.sub)?.id || '';
  }
  function condition(node, remove) {
    const row = element('div', '', 'rule-row');
    row.append(select(fields, node.field, 'Tipo de condição', (field) => {
      node.field = field; node.value = defaults(field); delete node.op; render();
    }));
    const range = ['year', 'duration'].includes(node.field);
    const text = ['title', 'artist', 'album'].includes(node.field);
    const operators = range ? [['between', 'Entre'], ['not_between', 'Fora do intervalo']] : text ? [['contains', 'Contém'], ['not_contains', 'Não contém'], ['is', 'É exatamente'], ['is_not', 'Não é']] : [['is', 'É'], ['is_not', 'Não é']];
    row.append(select(operators, node.op || operators[0][0], 'Operador da condição', (value) => { node.op = value; save(); }));
    if (range) {
      for (let index = 0; index < 2; index += 1) {
        const input = element('input'); input.type = 'number'; input.required = true;
        input.min = node.field === 'year' ? '1' : '0'; input.max = node.field === 'year' ? '9999' : '1440'; input.step = node.field === 'year' ? '1' : 'any';
        input.value = node.value[index]; input.setAttribute('aria-label', index === 0 ? 'Início do intervalo' : 'Fim do intervalo');
        input.addEventListener('input', () => { node.value[index] = Number(input.value); save(); }); row.append(input);
      }
    } else if (text) {
      const input = element('input'); input.value = node.value; input.required = true; input.maxLength = 500;
      input.setAttribute('aria-label', 'Texto da condição'); input.placeholder = 'Digite o texto';
      input.addEventListener('input', () => { node.value = input.value; save(); }); row.append(input);
    } else {
      const options = node.field === 'language' ? languageOptions : node.field === 'source' ? sources : node.field === 'liked' ? [['true', 'Sim'], ['false', 'Não']] : node.field === 'status' ? [['automatic', 'Automática'], ['confirmed', 'Confirmada por mim']] : genres.filter((item) => node.field !== 'subgenre' || item.sub).map((item) => [item.id, item.name]);
      row.append(select(options, String(node.value), 'Valor da condição', (value) => { node.value = node.field === 'liked' ? value === 'true' : value; save(); }));
    }
    row.append(button('Remover', 'rule-remove', remove)); return row;
  }
  function group(node, depth, remove) {
    const box = element('div', '', 'rule-group');
    const heading = element('div', '', 'rule-group-head');
    heading.append(select([['all', 'Atender a todas as condições'], ['any', 'Atender a qualquer condição']], node.mode, 'Combinação do grupo', (value) => { node.mode = value; save(); }));
    if (remove) heading.append(button('Remover grupo', 'rule-remove', remove));
    box.append(heading);
    node.children.forEach((child, index) => {
      const removeChild = () => { node.children.splice(index, 1); render(); };
      box.append(child.mode ? group(child, depth + 1, removeChild) : condition(child, removeChild));
    });
    const actions = element('div', '', 'rule-actions');
    actions.append(button('Adicionar condição', 'secondary', () => { node.children.push({ field: 'genre', value: defaults('genre') }); render(); }));
    if (depth < 5) actions.append(button('Adicionar grupo', 'secondary', () => { node.children.push({ mode: 'any', children: [{ field: 'genre', value: defaults('genre') }] }); render(); }));
    box.append(actions); return box;
  }
  function renderSort() {
    sortEditor.replaceChildren();
    order.forEach((criterion, index) => {
      const row = element('div', '', 'rule-row');
      row.append(element('span', `${index + 1}.`));
      row.append(select(sortFields, criterion.field, `Critério de ordenação ${index + 1}`, (value) => { criterion.field = value; customized = true; save(); }));
      row.append(select([['asc', 'Crescente'], ['desc', 'Decrescente']], criterion.direction, `Direção do critério ${index + 1}`, (value) => { criterion.direction = value; customized = true; save(); }));
      if (order.length > 1) row.append(button('Remover critério', 'rule-remove', () => { order.splice(index, 1); customized = true; renderSort(); save(); }));
      sortEditor.append(row);
    });
    const actions = element('div', '', 'rule-actions');
    if (order.length < 3) actions.append(button('Adicionar desempate', 'secondary', () => { order.push({ field: sortFields.find(([field]) => !order.some((item) => item.field === field))[0], direction: 'asc' }); customized = true; renderSort(); save(); }));
    actions.append(button('Restaurar ordem padrão', 'secondary', () => { customized = false; order = [{ field: 'release_date', direction: 'desc' }]; renderSort(); save(); }));
    sortEditor.append(actions);
  }
  function save() {
    if (exclude.children?.length || exclude.field) root.exclude = exclude; else delete root.exclude;
    if (customized) root.sort = order; else delete root.sort;
    if (limit.value) root.limit = Number(limit.value); else delete root.limit;
    root.deduplicate = deduplicate.value;
    output.value = JSON.stringify(root);
  }
  function render() {
    editor.replaceChildren(group(root, 0));
    exclusions.replaceChildren(group(exclude, 1));
    save();
  }
  limit.addEventListener('input', save); deduplicate.addEventListener('change', save);
  document.querySelector('#playlist-remove-analysis-scope')?.addEventListener('click', () => {
    delete root.catalog_scope;
    document.querySelector('#playlist-analysis-scope').hidden = true;
    save();
  });
  form.addEventListener('submit', save);
  renderSort(); render();
}
