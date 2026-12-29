// Mensagens públicas compartilhadas; detalhes técnicos ficam fora da interface.
export class SiteError extends Error {}
class ConnectionError extends Error {}

export function errorMessage(error, { submitting = false } = {}) {
  if (error instanceof SiteError) return error.message;
  if (navigator.onLine === false) return 'Você está sem conexão. Reconecte-se e tente novamente.';
  if (error instanceof ConnectionError || /failed to fetch|networkerror|load failed/i.test(error?.message || '')) {
    return submitting
      ? 'A conexão com o GenreFi foi interrompida. Não foi possível confirmar se a ação foi concluída. Confira o resultado antes de enviá-la novamente.'
      : 'Não foi possível conectar ao GenreFi. Verifique se o sistema está rodando e tente novamente em alguns instantes.';
  }
  return submitting
    ? 'Não foi possível confirmar o resultado desta ação. Atualize a página e confira os dados antes de tentar novamente.'
    : 'Não foi possível carregar os dados. Tente novamente em alguns instantes.';
}

export async function checkResponse(response, expected) {
  const type = response.headers.get('content-type') || '';
  if (!response.ok) {
    const messages = {
      401: 'Sua conexão precisa de autorização. Abra Configurações e conecte a conta novamente.',
      403: 'A solicitação não foi autorizada. Atualize a página e tente novamente. Se continuar, confira a conexão da conta em Configurações.',
      404: 'Este conteúdo não está mais disponível. Atualize a página para consultar os dados atuais.',
      409: 'Os dados mudaram ou esta operação já está em andamento. Atualize a página e confira o estado atual.',
      422: 'Há dados inválidos ou incompletos. Confira os campos e tente novamente.',
      429: 'O limite de consultas foi atingido. Aguarde um pouco antes de tentar novamente.',
      502: 'Um serviço não respondeu corretamente. Aguarde um pouco e tente novamente.',
      503: 'O sistema está temporariamente indisponível. Verifique se ele está rodando e tente novamente.',
      504: 'A consulta demorou mais que o esperado. Aguarde um pouco e tente novamente.',
    };
    let message = messages[response.status] || 'O sistema encontrou um erro ao processar a solicitação. Tente novamente em alguns instantes.';
    // Validações da aplicação já possuem mensagens específicas em português.
    if (response.status === 400) {
      try {
        const copy = response.clone();
        const detail = type.includes('application/json')
          ? (await copy.json()).error
          : new DOMParser().parseFromString(await copy.text(), 'text/html').querySelector('.lead')?.textContent;
        if (typeof detail === 'string' && detail.trim()) message = detail.trim();
      } catch { /* Mantém a mensagem pública de fallback. */ }
    }
    throw new SiteError(message);
  }
  if (!type.includes(expected)) throw new SiteError('O sistema retornou uma resposta inesperada. Atualize a página e tente novamente.');
  return response;
}


export function createError(message, title = 'Não foi possível concluir', { details = '', retry = null, live = true } = {}) {
  const container = document.createElement('div');
  container.className = 'site-status site-status-error';
  if (live) container.setAttribute('role', 'alert');
  const symbol = document.createElement('span'); symbol.className = 'site-status-symbol'; symbol.setAttribute('aria-hidden', 'true');
  const content = document.createElement('div');
  const heading = document.createElement('h2'); heading.textContent = title;
  const detail = document.createElement('p'); detail.textContent = message;
  content.className = 'site-status-content';
  content.append(heading, detail); container.append(symbol, content);
  if (details || retry) {
    const actions = document.createElement('div'); actions.className = 'site-status-actions';
    if (retry) {
      const button = document.createElement('button'); button.type = 'button'; button.className = 'secondary'; button.textContent = 'Tentar novamente';
      button.addEventListener('click', retry); actions.append(button);
    }
    if (details) {
      const button = document.createElement('button'); button.type = 'button'; button.className = 'secondary'; button.textContent = 'Ver detalhes do erro';
      button.addEventListener('click', () => showErrorDetails(details, title)); actions.append(button);
    }
    content.append(actions);
  }
  return container;
}


export async function readJson(response) {
  try {
    const data = await response.json();
    if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error();
    return data;
  }
  catch { throw new SiteError('Os dados chegaram incompletos ou em um formato inesperado. Atualize a página e tente novamente.'); }
}

export async function fetchSite(url, options = {}) {
  const controller = new AbortController();
  const cancel = () => controller.abort();
  const parent = options.signal;
  if (parent?.aborted) controller.abort();
  else parent?.addEventListener('abort', cancel, { once: true });
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, 45000);
  try { return await fetch(url, { ...options, signal: controller.signal }); }
  catch (error) {
    if (timedOut) throw new SiteError(options.method === 'POST'
      ? 'O sistema demorou a responder. Não foi possível confirmar se a ação foi concluída. Confira o resultado antes de enviá-la novamente.'
      : 'O sistema demorou a responder. Aguarde um pouco e tente novamente.');
    if (error instanceof TypeError) throw new ConnectionError();
    throw error;
  } finally {
    clearTimeout(timer); parent?.removeEventListener('abort', cancel);
  }
}


export function showErrorDetails(message, title = 'Detalhes do erro') {
  document.dispatchEvent(new CustomEvent('genrefi:show-error', { detail: { message, title } }));
}
