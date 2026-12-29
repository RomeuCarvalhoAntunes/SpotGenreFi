// Loading visual padrão; o quadro e as barras mantêm dimensões fixas.
export function createLoading(message = 'Carregando dados…') {
  const container = document.createElement('div');
  container.className = 'site-loading';
  container.setAttribute('role', 'status');
  container.setAttribute('aria-live', 'polite');
  const wave = document.createElement('span');
  wave.className = 'site-loading-wave';
  wave.setAttribute('aria-hidden', 'true');
  for (let i = 0; i < 7; i++) wave.append(document.createElement('i'));
  const caption = document.createElement('p');
  caption.textContent = message;
  container.append(wave, caption);
  return container;
}
