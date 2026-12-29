import { createLoading } from './loading.mjs';
import { checkResponse, errorMessage, SiteError } from './errors.mjs';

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
}
async function open(value, replace = false, options = {}, preserveForm = false) {
  const url = sameOrigin(value);
  const opening = !dialog.open;
  if (opening) origin = document.activeElement;
  if (!replace && current) history.push(preserveForm ? { url: current, nodes: [...body.childNodes], title: title.textContent, scroll: body.scrollTop } : current);
  current = url.href;
  request?.abort(); request = new AbortController();
  body.setAttribute('aria-busy', 'true');
  body.replaceChildren(createLoading('Carregando detalhes…')); title.textContent = 'Detalhes'; back.hidden = history.length === 0;
  if (opening) dialog.showModal();
  try {
    const response = await fetch(url, { ...options, signal: request.signal, headers: { Accept: 'text/html' } });
    await checkResponse(response, 'text/html');
    if (response.ok) current = response.url;
    install(await response.text());
  } catch (error) {
    if (error.name !== 'AbortError') {
      const message = document.createElement('p'); message.setAttribute('role', 'alert');
      message.textContent = errorMessage(error, { submitting: options.method === 'POST' });
      body.replaceChildren(message);
      if (!options.method || options.method === 'GET') {
        const retry = document.createElement('button'); retry.type = 'button'; retry.className = 'secondary'; retry.textContent = 'Tentar novamente';
        retry.addEventListener('click', () => open(url, true)); body.append(retry);
      }
      back.hidden = history.length === 0;
    }
  } finally { body.removeAttribute('aria-busy'); }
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
  if (event.submitter?.hasAttribute('data-modal-push')) {
    open(action, false, { method: 'POST', body: new FormData(form, event.submitter) }, true);
    return;
  }
  try {
    const response = await fetch(action, { method: 'POST', body: new FormData(form, event.submitter), headers: { Accept: 'text/html' } });
    await checkResponse(response, 'text/html');
    current = response.url; install(await response.text());
  } catch (error) {
    const message = document.createElement('p'); message.setAttribute('role', 'alert'); message.textContent = errorMessage(error, { submitting: true }); body.querySelector('[data-request-error]')?.remove(); message.dataset.requestError = '1'; body.prepend(message);
  }
});
