const panel = document.querySelector('#codex-connection');
if (panel) {
  const find = name => panel.querySelector(`[data-codex-${name}]`);
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  let models = [], timer, waiting = false;
  function efforts() {
    const model = models.find(m => m.id === find('model').value);
    find('effort').replaceChildren(...(model?.efforts || []).map(value => new Option(value, value, false, value === model.default_effort)));
    panel.querySelectorAll('[data-codex-run]').forEach(button => { button.disabled = !model || !find('effort').value || button.dataset.blocked === '1' || document.querySelector('#global-job')?.textContent === 'Processando'; });
  }
  function show(state) {
    waiting = !!state.login;
    find('status').textContent = state.connected ? `Conta ChatGPT conectada${state.plan ? ` · ${state.plan}` : ''}.` : waiting ? 'Aguardando sua autorização no ChatGPT.' : 'Conta ChatGPT desconectada.';
    find('error').textContent = state.error || '';
    find('connect').hidden = state.connected || waiting;
    find('disconnect').hidden = !state.connected && !waiting;
    find('login').hidden = !waiting;
    find('code').textContent = state.login?.userCode || '';
    find('research').hidden = !state.connected;
    if (state.models) {
      models = state.models;
      const selected = state.options?.model;
      find('model').replaceChildren(...models.map(m => new Option(m.name, m.id, false, selected ? m.id === selected : m.default)));
      efforts();
      if ([...find('effort').options].some(option => option.value === state.options?.effort)) find('effort').value = state.options.effort;
    }
    clearTimeout(timer);
    if (waiting) timer = setTimeout(() => refresh(true), 3000);
  }
  async function call(path, method = 'GET') {
    const response = await fetch(`/languages/codex/${path}`, {method, credentials: 'same-origin', cache: 'no-store', headers: method === 'POST' ? {'X-CSRF-Token': csrf} : {}});
    if (!response.headers.get('content-type')?.includes('application/json')) throw new Error('Não foi possível concluir a conexão. Atualize a página e tente novamente.');
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Não foi possível concluir a conexão.');
    return data;
  }
  async function refresh(loadModels = false) {
    try { show(await call(`status${loadModels ? '?models=true' : ''}`)); }
    catch (error) { find('error').textContent = error.message; }
  }
  for (const action of ['connect', 'disconnect']) find(action).addEventListener('click', async event => {
    const button = event.currentTarget;
    button.disabled = true;
    button.dataset.blocked = '1';
    try { show(await call(action, 'POST')); if (action === 'disconnect') models = []; else await refresh(true); }
    catch (error) { find('error').textContent = error.message; }
    finally { delete button.dataset.blocked; button.disabled = false; }
  });
  find('model').addEventListener('change', efforts);
  const advanced = panel.closest('details');
  if (advanced && !advanced.open) {
    const load = () => { if (advanced.open) { advanced.removeEventListener('toggle', load); refresh(true); } };
    advanced.addEventListener('toggle', load);
  } else refresh(true);
  window.addEventListener('pagehide', () => clearTimeout(timer), {once: true});
}
