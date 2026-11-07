(() => {
  const fields = [
    ['genre', 'Qualquer gênero'], ['primary_genre', 'Gênero principal'], ['subgenre', 'Subgênero'],
    ['region', 'Região'], ['language', 'Idioma'], ['release_date', 'Lançamento'],
    ['version_type', 'Versão'], ['liked', 'Curtida'], ['artist', 'Artista']
  ];
  const operators = [['eq', 'é'], ['neq', 'não é'], ['gte', 'a partir de'], ['lte', 'até'], ['contains', 'contém']];
  const regions = ['brasileira', 'latina', 'internacional', 'mista', 'instrumental', 'outra'];
  const versions = ['original', 'remix', 'ao_vivo', 'acustica', 'remaster', 'cover', 'outra'];
  function select(options, selected, className) {
    const node = document.createElement('select'); node.className = className;
    options.forEach(([value, label]) => { const option = document.createElement('option'); option.value = value; option.textContent = label; option.selected = value === selected; node.append(option); });
    return node;
  }
  function valueNode(field, value, genres) {
    let choices;
    if (field === 'genre') choices = genres.map(g => [g.slug, g.name]);
    if (field === 'primary_genre') choices = genres.filter(g => g.kind === 'primary').map(g => [g.slug, g.name]);
    if (field === 'subgenre') choices = genres.filter(g => g.kind === 'subgenre').map(g => [g.slug, g.name]);
    if (field === 'region') choices = regions.map(v => [v, v]);
    if (field === 'version_type') choices = versions.map(v => [v, v]);
    if (field === 'liked') choices = [['true', 'Sim'], ['false', 'Não']];
    if (choices) return select(choices, String(value ?? choices[0]?.[0] ?? ''), 'condition-value');
    const input = document.createElement('input'); input.className = 'condition-value'; input.value = value ?? '';
    input.placeholder = field === 'release_date' ? 'AAAA-MM-DD' : field === 'language' ? 'pt, es, en…' : 'Valor';
    return input;
  }
  function condition(rule, genres) {
    const row = document.createElement('div'); row.className = 'rule-condition';
    const field = select(fields, rule.field || 'genre', 'condition-field');
    const operator = select(operators, rule.operator || 'eq', 'condition-operator');
    const holder = document.createElement('span'); holder.className = 'value-holder';
    const updateValue = (value) => { holder.replaceChildren(valueNode(field.value, value, genres));
      [...operator.options].forEach(option => { option.disabled = (field.value !== 'release_date' && ['gte', 'lte'].includes(option.value)) || (field.value === 'liked' && !['eq', 'neq'].includes(option.value)); });
      if (operator.selectedOptions[0]?.disabled) operator.value = 'eq';
    };
    field.addEventListener('change', () => updateValue('')); updateValue(rule.value);
    const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'icon-button'; remove.textContent = '×'; remove.title = 'Remover condição'; remove.onclick = () => row.remove();
    row.append(field, operator, holder, remove); return row;
  }
  function group(rule, genres, depth = 0) {
    const box = document.createElement('div'); box.className = 'rule-group';
    const head = document.createElement('div'); head.className = 'rule-group-head';
    const join = select([['and', 'Todas (E)'], ['or', 'Qualquer (OU)']], rule.op || 'and', 'group-op');
    const addCondition = document.createElement('button'); addCondition.type = 'button'; addCondition.textContent = '+ condição';
    const addGroup = document.createElement('button'); addGroup.type = 'button'; addGroup.textContent = '+ grupo'; addGroup.disabled = depth >= 5;
    const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Remover grupo'; remove.className = 'link-button'; remove.onclick = () => box.remove();
    head.append(join, addCondition, addGroup); if (depth) head.append(remove);
    const children = document.createElement('div'); children.className = 'rule-children';
    (rule.children || []).forEach(child => children.append(child.op ? group(child, genres, depth + 1) : condition(child, genres)));
    addCondition.onclick = () => children.append(condition({field: 'genre', operator: 'eq', value: genres[0]?.slug || ''}, genres));
    addGroup.onclick = () => children.append(group({op: 'and', children: [{field: 'genre', operator: 'eq', value: genres[0]?.slug || ''}]}, genres, depth + 1));
    box.append(head, children); return box;
  }
  function serialize(node) {
    if (node.classList.contains('rule-group')) {
      const children = [...node.querySelector(':scope > .rule-children').children].map(serialize);
      if (!children.length) throw new Error('Cada grupo precisa de ao menos uma condição.');
      return {op: node.querySelector(':scope > .rule-group-head .group-op').value, children};
    }
    return {field: node.querySelector('.condition-field').value, operator: node.querySelector('.condition-operator').value, value: node.querySelector('.condition-value').value};
  }
  document.querySelectorAll('.rule-form').forEach(form => {
    const mount = form.querySelector('.rule-builder');
    const genres = JSON.parse(mount.dataset.genres || '[]');
    const initial = mount.dataset.rule ? JSON.parse(mount.dataset.rule) : {op: 'and', children: [{field: 'genre', operator: 'eq', value: genres[0]?.slug || ''}]};
    mount.append(group(initial.op ? initial : {op: 'and', children: [initial]}, genres));
    form.addEventListener('submit', event => {
      try { form.querySelector('[name="rule_json"]').value = JSON.stringify(serialize(mount.firstElementChild)); }
      catch (error) { event.preventDefault(); alert(error.message); }
    });
  });
})();
