const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
const themeButton = document.querySelector('#theme-toggle');
try {
  const preference = localStorage.getItem('genrefi-theme') || localStorage.getItem('spotgenrefi-theme');
  const theme = preference || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.dataset.theme = theme;
} catch {
  document.documentElement.dataset.theme = 'light';
}
themeButton?.addEventListener('click', () => {
  const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('genrefi-theme', theme); } catch { /* Preferência limitada à sessão. */ }
});

document.querySelector('#select-all')?.addEventListener('change', (event) => {
  document.querySelectorAll('input[name="uris"]:not(:disabled)').forEach((input) => {
    input.checked = event.target.checked;
  });
});

const statusNames = { running: 'Em andamento', done: 'Concluído', interrupted: 'Interrompido', stopped: 'Parado' };
let polling = false;
async function refreshProgress() {
  if (polling || document.hidden) return;
  polling = true;
  try {
    const response = await fetch('/api/progress', { headers: { Accept: 'application/json' } });
    if (!response.ok) return;
    const data = await response.json();
    const unhandled = document.dispatchEvent(new CustomEvent('genrefi:progress', { detail: data, cancelable: true }));
    if (unhandled) document.querySelectorAll('[data-stat]').forEach((element) => {
      element.textContent = data[element.dataset.stat]?.toLocaleString('pt-BR') ?? '—';
    });
    for (const [id, count] of Object.entries(data.counts)) {
      document.querySelectorAll('[data-genre-count]').forEach((element) => {
        if (element.dataset.genreCount === id) element.textContent = count.accepted;
      });
      const pending = document.querySelector(`[data-genre-pending="${CSS.escape(id)}"]`);
      if (pending) pending.textContent = count.suggested;
      const recent = document.querySelector(`[data-genre-new="${CSS.escape(id)}"]`);
      if (recent) recent.textContent = count.new;
      const bar = document.querySelector(`[data-genre-bar="${CSS.escape(id)}"]`);
      if (bar) { bar.value = count.accepted; bar.max = data.total || 1; }
    }
    if (data.job) {
      const job = data.job;
      for (const [id, value] of Object.entries({
        'job-message': job.message, 'job-stage': job.stage, 'job-state': statusNames[job.state] || job.state,
        'job-count': job.total ? `${job.processed} de ${job.total}` : job.stage,
      })) {
        const element = document.getElementById(id);
        if (element) element.textContent = value;
      }
      const progress = document.getElementById('job-progress');
      if (progress) {
        if (job.state === 'running' && !job.total) progress.removeAttribute('value');
        else { progress.max = job.total || 1; progress.value = job.processed; }
      }
    }
    const global = document.getElementById('global-job');
    if (global) global.textContent = data.busy ? 'Processando sua biblioteca' : 'Pronto para uma nova sessão';
    document.querySelectorAll('[data-idle]').forEach((button) => {
      const action = button.form?.getAttribute('action') || '';
      const requiresConnection = action === '/jobs/import' || action.startsWith('/preview/') || action === '/settings/refresh-playlists';
      button.disabled = data.busy || button.dataset.blocked === '1' || (requiresConnection && document.body.dataset.connected !== '1');
    });
  } catch {
    const global = document.getElementById('global-job');
    if (global) global.textContent = 'Reconectando ao painel';
  } finally {
    polling = false;
  }
}
setInterval(refreshProgress, document.querySelector('#job-progress') ? 2500 : 5000);
refreshProgress();

const editor = document.querySelector('#rule-editor');
if (editor) {
  const form = document.querySelector('#playlist-form');
  const output = document.querySelector('#rules-json');
  const genres = [...document.querySelectorAll('#rule-options span')].map((item) => ({
    id: item.dataset.id, name: item.dataset.name, sub: item.dataset.sub === '1',
  }));
  const languageOptions = Object.entries(JSON.parse(editor.dataset.languages));
  const root = JSON.parse(editor.dataset.initial);

  function element(tag, text, className) {
    const item = document.createElement(tag);
    if (text) item.textContent = text;
    if (className) item.className = className;
    return item;
  }

  function select(options, value, label, onChange) {
    const input = element('select');
    input.setAttribute('aria-label', label);
    options.forEach(([key, text]) => {
      const option = element('option', text);
      option.value = key;
      input.append(option);
    });
    input.value = value;
    input.addEventListener('change', () => onChange(input.value));
    return input;
  }

  function button(text, className, callback) {
    const item = element('button', text, className);
    item.type = 'button';
    item.addEventListener('click', callback);
    return item;
  }

  function condition(node, remove) {
    const row = element('div', '', 'rule-row');
    row.append(select([['genre', 'Gênero'], ['subgenre', 'Subgênero'], ['year', 'Ano de lançamento'], ['language', 'Idioma']], node.field, 'Tipo de condição', (value) => {
      node.field = value;
      node.value = value === 'year' ? [2000, 2010] : value === 'language' ? 'pt-BR' : (genres.find((item) => value !== 'subgenre' || item.sub)?.id || '');
      render();
    }));
    if (node.field === 'year') {
      for (let index = 0; index < 2; index += 1) {
        const input = element('input');
        input.type = 'number'; input.min = '1'; input.max = '9999'; input.required = true;
        input.value = node.value[index];
        input.setAttribute('aria-label', index === 0 ? 'Ano inicial' : 'Ano final');
        input.addEventListener('input', () => { node.value[index] = Number(input.value); save(); });
        row.append(input);
      }
    } else {
      const options = node.field === 'language' ? languageOptions : genres.filter((item) => node.field !== 'subgenre' || item.sub).map((item) => [item.id, item.name]);
      row.append(select(options, node.value, 'Valor da condição', (value) => { node.value = value; save(); }));
    }
    row.append(button('Remover', 'rule-remove', remove));
    return row;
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
    actions.append(button('Adicionar condição', 'secondary', () => {
      node.children.push({ field: 'genre', value: genres[0]?.id || '' }); render();
    }));
    if (depth < 5) actions.append(button('Adicionar grupo', 'secondary', () => {
      node.children.push({ mode: 'any', children: [{ field: 'genre', value: genres[0]?.id || '' }] }); render();
    }));
    box.append(actions);
    return box;
  }

  function save() { output.value = JSON.stringify(root); }
  function render() { editor.replaceChildren(group(root, 0)); save(); }
  form.addEventListener('submit', save);
  render();
}
