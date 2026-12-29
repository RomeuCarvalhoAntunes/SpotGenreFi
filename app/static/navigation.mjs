// Mantém a subaba ativa visível em telas pequenas, sem deslocar a página.
document.querySelectorAll('[data-workspace-tabs]').forEach(nav => {
  const current = nav.querySelector('[aria-current]');
  if (current && nav.scrollWidth > nav.clientWidth) {
    nav.scrollLeft = current.offsetLeft - nav.offsetLeft - (nav.clientWidth - current.offsetWidth) / 2;
  }
});
document.querySelectorAll('[data-workspace-menu]').forEach(menu => {
  document.addEventListener('click', event => { if (!menu.contains(event.target)) menu.open = false; });
  menu.addEventListener('keydown', event => {
    if (event.key === 'Escape') { menu.open = false; menu.querySelector('summary').focus(); }
  });
});

// O passo seguinte aguarda o encerramento da operação atual.
document.addEventListener('click', event => {
  if (event.target.closest('[data-wizard-next][aria-disabled="true"]')) event.preventDefault();
});
document.addEventListener('genrefi:progress', event => {
  document.querySelectorAll('[data-wizard-next]').forEach(link => {
    if (event.detail.busy) link.setAttribute('aria-disabled', 'true');
    else link.removeAttribute('aria-disabled');
  });
});
