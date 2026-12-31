import { createLoading } from './loading.mjs';
import { fetchSite, readJson, checkResponse, errorMessage, SiteError, createError } from './errors.mjs';

const dialog = document.querySelector('#detail-dialog');
const body = document.querySelector('#dialog-content');
const back = document.querySelector('#dialog-back');
const title = document.querySelector('#detail-dialog-title');
let history = [];
let current = null;
let request = null;
let origin = null;

function sameOrigin(value) {
  const url = new URL(value, location.href);
  if (url.origin !== location.origin) throw new SiteError('Este endereço não pertence ao GenreFi.');
  return url;
}
function install(html) {
  const parsed = new DOMParser().parseFromString(html, 'text/html');
  const content = parsed.querySelector('[data-modal-content]') || parsed.querySelector('#main');
  if (!content) throw new SiteError('Os detalhes não estão disponíveis nesta resposta. Atualize a página e tente novamente.');
  content.querySelectorAll('script, iframe, object, [data-workspace-navigation]').forEach((node) => node.remove());
  body.replaceChildren(...content.childNodes);
  title.textContent = content.dataset.popupTitle || body.querySelector('h1,h2')?.textContent || 'Detalhes';
  title.title = title.textContent;
  back.hidden = history.length === 0;
  body.scrollTop = 0;
  document.dispatchEvent(new CustomEvent('genrefi:modal-installed'));
}
async function open(value, replace = false, options = {}, preserveForm = false) {
  const url = sameOrigin(value);
  const opening = !dialog.open;
  if (opening) origin = document.activeElement;
  if (!replace && current) history.push(preserveForm ? { url: current, nodes: [...body.childNodes], title: title.textContent, scroll: body.scrollTop } : current);
  current = url.href;
  request?.abort(); request = new AbortController();
  const activeRequest = request;
  body.setAttribute('aria-busy', 'true');
  body.replaceChildren(createLoading('Carregando detalhes…')); title.textContent = 'Detalhes'; back.hidden = history.length === 0;
  if (opening) dialog.showModal();
  try {
    const response = await fetchSite(url, { ...options, signal: activeRequest.signal, headers: { Accept: 'text/html' } });
    if (activeRequest.signal.aborted || request !== activeRequest) return;
    await checkResponse(response, 'text/html');
    if (response.ok) current = response.url;
    const html = await response.text();
    if (!activeRequest.signal.aborted) install(html);
  } catch (error) {
    if (error.name !== 'AbortError' && !activeRequest.signal.aborted) {
      const canRetry = !options.method || options.method === 'GET';
      const message = createError(errorMessage(error, { submitting: options.method === 'POST' }), 'Não foi possível carregar estes detalhes', {
        retry: canRetry ? () => open(url, true) : null,
      });
      body.replaceChildren(message);
      back.hidden = history.length === 0;
    }
  } finally { if (request === activeRequest) body.removeAttribute('aria-busy'); }
}
document.addEventListener('click', (event) => {
  const link = event.target.closest('[data-modal-url]');
  if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) return;
  event.preventDefault();
  if (!dialog.open) { history = []; current = null; }
  open(link.dataset.modalUrl, link.hasAttribute('data-modal-replace'));
});
document.addEventListener('submit', (event) => {
  if (!event.submitter?.matches('[data-preview-playlist]')) return;
  event.preventDefault();
  if (!dialog.open) { history = []; current = null; }
  open(event.submitter.formAction, false, { method: 'POST', body: new FormData(event.target, event.submitter) });
});
back?.addEventListener('click', () => {
  const previous = history.pop();
  if (!previous) return;
  if (typeof previous === 'string') { open(previous, true); return; }
  request?.abort(); current = previous.url;
  body.replaceChildren(...previous.nodes); title.textContent = previous.title;
  back.hidden = history.length === 0; body.scrollTop = previous.scroll;
  document.dispatchEvent(new CustomEvent('genrefi:modal-installed'));
});
document.querySelector('#dialog-close')?.addEventListener('click', () => dialog.close());
dialog?.addEventListener('close', () => { request?.abort(); history = []; current = null; origin?.focus(); });
dialog?.addEventListener('click', (event) => { if (event.target === dialog) { const rect = dialog.getBoundingClientRect(); if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close(); } });
function selectTab(tab) {
  const group = tab.closest('[role="tablist"]');
  const scope = tab.closest('[data-modal-content]') || tab.closest('#dialog-content') || document;
  group.querySelectorAll('[role="tab"]').forEach((item) => {
    const selected = item === tab;
    item.setAttribute('aria-selected', String(selected)); item.tabIndex = selected ? 0 : -1;
    const panel = scope.querySelector(`#${CSS.escape(item.getAttribute('aria-controls'))}`); if (panel) panel.hidden = !selected;
  });
}
document.addEventListener('click', (event) => { const tab = event.target.closest('[role="tab"]'); if (tab) selectTab(tab); });
document.addEventListener('keydown', (event) => {
  if (!event.target.matches('[role="tab"]') || !['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
  event.preventDefault(); const tabs = [...event.target.closest('[role="tablist"]').querySelectorAll('[role="tab"]')];
  const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (tabs.indexOf(event.target) + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
  selectTab(tabs[index]); tabs[index].focus();
});
body?.addEventListener('submit', async (event) => {
  const form = event.target;
  if (form.method.toLowerCase() !== 'post') return;
  const action = sameOrigin(event.submitter?.hasAttribute('formaction') ? event.submitter.formAction : form.action);
  if (action.pathname.startsWith('/jobs/')) return;
  event.preventDefault();
  if (form.dataset.submitting === '1') return;
  if (event.submitter?.hasAttribute('data-modal-push')) {
    open(action, false, { method: 'POST', body: new FormData(form, event.submitter) }, true);
    return;
  }
  form.dataset.submitting = '1';
  const submitter = event.submitter;
  const payload = new FormData(form, submitter);
  if (submitter) submitter.disabled = true;
  try {
    const response = await fetchSite(action, { method: 'POST', body: payload, headers: { Accept: 'text/html' } });
    await checkResponse(response, 'text/html');
    current = response.url; install(await response.text());
    document.dispatchEvent(new CustomEvent('genrefi:record-updated', { detail: { path: action.pathname } }));
  } catch (error) {
    const message = createError(errorMessage(error, { submitting: true })); body.querySelector('[data-request-error]')?.remove(); message.dataset.requestError = '1'; body.prepend(message);
  } finally { delete form.dataset.submitting; if (submitter) submitter.disabled = false; }
});


// Detalhes de uma falha já conhecida: abre sem fazer outra consulta ao servidor.
document.addEventListener('genrefi:show-error', (event) => {
  if (!dialog || !body) return;
  const detail = event.detail;
  if (dialog.open) history.push({ url: current, nodes: [...body.childNodes], title: title.textContent, scroll: body.scrollTop });
  else { history = []; origin = document.activeElement; }
  request?.abort(); current = null;
  body.removeAttribute('aria-busy');
  body.replaceChildren(createError(detail.message, detail.title, { live: false }));
  title.textContent = 'Detalhes do erro'; title.title = title.textContent;
  back.hidden = history.length === 0;
  if (!dialog.open) dialog.showModal();
});


// Busca paginada em popup, sem sair da primeira etapa.
document.addEventListener('submit', event => {
  const form = event.target.closest('form[data-modal-get]');
  if (!form || form.method.toLowerCase() !== 'get') return;
  event.preventDefault();
  const url = sameOrigin(form.action);
  url.search = new URLSearchParams(new FormData(form)).toString();
  open(url, true);
});
