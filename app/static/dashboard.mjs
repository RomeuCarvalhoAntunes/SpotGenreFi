import { genreMatches, jobPhase, playlistMatches } from './presentation.mjs';

const formatter = new Intl.NumberFormat('pt-BR');
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
const counters = new WeakMap();
const motionButtons = [...document.querySelectorAll('[data-motion-toggle]')];
let motionPreference = 'running';
try { motionPreference = localStorage.getItem('genrefi-motion') || localStorage.getItem('spotgenrefi-motion') || 'running'; } catch { /* Preferência da sessão. */ }

function motionAllowed() {
  return !reducedMotion.matches && motionPreference !== 'paused' && !document.hidden;
}

function text(element, value) {
  if (element && element.textContent !== String(value)) element.textContent = value;
}

function finishCounters() {
  document.querySelectorAll('[data-stat], [data-insight], [data-playlist-stat]').forEach((element) => {
    const state = counters.get(element);
    if (state) { cancelAnimationFrame(state.frame); text(element, state.target === null ? '—' : formatter.format(state.target)); }
  });
}

function applyMotion() {
  document.documentElement.dataset.motion = reducedMotion.matches ? 'reduced' : motionPreference;
  motionButtons.forEach((button) => {
    button.disabled = reducedMotion.matches;
    button.setAttribute('aria-pressed', String(reducedMotion.matches || motionPreference === 'paused'));
    text(button, reducedMotion.matches ? 'Movimento reduzido' : motionPreference === 'paused' ? 'Ativar animações' : 'Pausar animações');
  });
  if (!motionAllowed()) finishCounters();
}

motionButtons.forEach((button) => button.addEventListener('click', () => {
  motionPreference = motionPreference === 'paused' ? 'running' : 'paused';
  try { localStorage.setItem('genrefi-motion', motionPreference); } catch { /* Preferência da sessão. */ }
  applyMotion();
}));
reducedMotion.addEventListener('change', applyMotion);
document.addEventListener('visibilitychange', () => {
  document.documentElement.dataset.visibility = document.hidden ? 'hidden' : 'visible';
  if (document.hidden) finishCounters();
});
applyMotion();

function number(element, value, initial = false) {
  if (value === null || value === undefined) { text(element, '—'); counters.set(element, { target: null, frame: 0 }); return; }
  const target = Number(value) || 0;
  const previous = counters.get(element);
  if (previous?.target === target) return;
  if (previous) cancelAnimationFrame(previous.frame);
  const state = { target, frame: 0 };
  counters.set(element, state);
  if (!motionAllowed()) { text(element, formatter.format(target)); return; }
  const startValue = initial ? 0 : Number(element.textContent.replace(/[^0-9]/g, '')) || 0;
  if (startValue === target) { text(element, formatter.format(target)); return; }
  const start = performance.now();
  function frame(now) {
    const progress = Math.min((now - start) / 650, 1);
    const eased = 1 - (1 - progress) ** 3;
    text(element, formatter.format(Math.round(startValue + (target - startValue) * eased)));
    if (progress < 1 && motionAllowed()) state.frame = requestAnimationFrame(frame);
    else text(element, formatter.format(target));
  }
  state.frame = requestAnimationFrame(frame);
}

document.querySelectorAll('[data-stat], [data-insight], [data-playlist-stat]').forEach((element) => {
  if (element.textContent.trim() !== '—') number(element, Number(element.textContent.replace(/[^0-9]/g, '')), true);
});

if ('IntersectionObserver' in window && motionAllowed()) {
  const observer = new IntersectionObserver((entries) => entries.forEach((entry) => {
    if (entry.isIntersecting) { entry.target.dataset.reveal = 'visible'; observer.unobserve(entry.target); }
  }), { threshold: 0.04 });
  document.querySelectorAll('.reveal').forEach((element) => { element.dataset.reveal = 'pending'; observer.observe(element); });
}

function element(tag, className = '') {
  const node = document.createElement(tag);
  if (className) node.className = className;
  return node;
}

// Atualiza linhas existentes para preservar o foco do teclado durante as consultas.
function chart(id, items, field, maximum, emptyMessage) {
  const container = document.getElementById(id);
  if (!container) return;
  const existing = new Map([...container.querySelectorAll('[data-chart-id]')].map((row) => [row.dataset.chartId, row]));
  container.querySelector('.chart-empty')?.remove();
  items.forEach((item, index) => {
    let row = existing.get(item.id);
    if (!row) {
      row = element('a', 'chart-row');
      row.dataset.chartId = item.id;
      const heading = element('div'); heading.append(element('span'), element('b'));
      row.append(heading, element('progress'));
    }
    row.href = `/tracks?${field}=${encodeURIComponent(item.id)}`;
    text(row.querySelector('span'), item.name);
    text(row.querySelector('b'), formatter.format(item.count));
    const progress = row.querySelector('progress');
    progress.max = maximum || 1; progress.value = item.count;
    progress.setAttribute('aria-label', `${item.name}: ${formatter.format(item.count)} faixas`);
    if (container.children[index] !== row) container.insertBefore(row, container.children[index] || null);
    existing.delete(item.id);
  });
  existing.forEach((row) => row.remove());
  if (!items.length) { const empty = element('p', 'chart-empty'); empty.textContent = emptyMessage; container.append(empty); }
}

function recentClassifications(items) {
  const container = document.querySelector('#recent-classifications');
  if (!container) return;
  const existing = new Map([...container.querySelectorAll('[data-activity-uri]')].map((row) => [row.dataset.activityUri, row]));
  container.querySelector('.chart-empty')?.remove();
  items.forEach((item, index) => {
    let row = existing.get(item.uri);
    if (!row) {
      row = element('a', 'activity-row'); row.dataset.activityUri = item.uri;
      const icon = element('span', 'activity-mark'); icon.textContent = '♫'; icon.setAttribute('aria-hidden', 'true');
      const copy = element('span', 'activity-copy'); copy.append(element('strong'), element('small'));
      row.append(icon, copy, element('span', 'badge muted'));
    }
    row.href = `/music-details?uri=${encodeURIComponent(item.uri)}`;
    row.dataset.modalUrl = row.href;
    text(row.querySelector('strong'), item.title); text(row.querySelector('small'), item.artists);
    text(row.querySelector('.badge'), item.genre);
    if (container.children[index] !== row) container.insertBefore(row, container.children[index] || null);
    existing.delete(item.uri);
  });
  existing.forEach((row) => row.remove());
  if (!items.length) { const empty = element('p', 'chart-empty'); empty.textContent = 'As classificações aceitas aparecerão aqui com o avanço da análise.'; container.append(empty); }
}

let genreFilter = 'all';
const genreSearch = document.querySelector('[data-genre-search]');
function filterGenres() {
  let visible = 0;
  document.querySelectorAll('[data-genre-card]').forEach((card) => {
    const show = genreMatches({ name: card.dataset.genreName, count: Number(card.dataset.genreAccepted) }, genreSearch?.value, genreFilter);
    card.hidden = !show; visible += Number(show);
  });
  const empty = document.querySelector('#genre-no-results');
  if (empty) empty.hidden = visible > 0;
}
genreSearch?.addEventListener('input', filterGenres);
document.querySelectorAll('[data-genre-filter]').forEach((button) => button.addEventListener('click', () => {
  genreFilter = button.dataset.genreFilter;
  document.querySelectorAll('[data-genre-filter]').forEach((other) => other.setAttribute('aria-pressed', String(other === button)));
  filterGenres();
}));

let playlistFilter = 'all';
const playlistSearch = document.querySelector('[data-playlist-search]');
function filterPlaylists() {
  const cards = [...document.querySelectorAll('[data-playlist-card]')];
  let visible = 0;
  cards.forEach((card) => {
    const show = playlistMatches({ name: card.dataset.playlistName, enabled: card.dataset.playlistEnabled === '1', state: card.dataset.playlistState }, playlistSearch?.value, playlistFilter);
    card.hidden = !show; visible += Number(show);
  });
  const empty = document.querySelector('[data-playlist-no-results]');
  if (empty) empty.hidden = visible > 0 || cards.length === 0;
  text(document.querySelector('[data-playlist-results]'), `${visible} playlists nesta seleção.`);
}
playlistSearch?.addEventListener('input', filterPlaylists);
document.querySelectorAll('[data-playlist-filter]').forEach((button) => button.addEventListener('click', () => {
  playlistFilter = button.dataset.playlistFilter;
  document.querySelectorAll('[data-playlist-filter]').forEach((other) => other.setAttribute('aria-pressed', String(other === button)));
  filterPlaylists();
}));

const playlistStates = { pending: 'Pendente', synced: 'Sincronizada', syncing: 'Sincronizando', interrupted: 'Interrompido' };
function updatePlaylists(items) {
  document.querySelectorAll('[data-playlist-card]').forEach((card) => {
    const item = items.find((playlist) => String(playlist.id) === card.dataset.playlistCard);
    if (!item) return;
    card.dataset.playlistName = item.name;
    card.dataset.playlistEnabled = item.enabled ? '1' : '0';
    card.dataset.playlistState = item.state;
    text(card.querySelector('h2 a'), item.name);
    const cover = card.querySelector('.playlist-cover');
    cover?.setAttribute('aria-label', `Editar ${item.name}`);
    const badge = card.querySelector('[data-playlist-badge]');
    if (badge) { text(badge, item.enabled ? playlistStates[item.state] || item.state : 'Pausada'); badge.className = `badge ${item.enabled && item.state === 'synced' ? 'success' : 'muted'}`; }
    text(card.querySelector('[data-playlist-date]'), item.synced_at ? `Última sincronização · ${item.synced_at.slice(0, 10)}` : 'Aguardando primeira sincronização');
  });
  const metrics = { total: items.length, enabled: items.filter((item) => item.enabled).length, synced: items.filter((item) => item.enabled && item.state === 'synced').length };
  document.querySelectorAll('[data-playlist-stat]').forEach((node) => number(node, metrics[node.dataset.playlistStat]));
  filterPlaylists();
}

document.addEventListener('genrefi:progress', (event) => {
  const data = event.detail;
  document.querySelectorAll('[data-stat]').forEach((node) => number(node, data[node.dataset.stat]));
  const insights = data.insights;
  if (insights) {
    document.querySelectorAll('[data-insight]').forEach((node) => number(node, insights[node.dataset.insight]));
    const ring = document.querySelector('.ring-fill');
    ring?.setAttribute('stroke-dasharray', `${insights.coverage} 100`);
    document.querySelector('#coverage-chart')?.setAttribute('aria-label', `${insights.coverage}% do catálogo classificado`);
    text(document.querySelector('#review-agreement'), insights.review_agreement === null ? '—' : `${insights.review_agreement}%`);
    chart('genre-ranking', insights.genre_ranking, 'genre', insights.genre_ranking[0]?.count, 'Os gêneros aparecerão conforme as faixas forem classificadas.');
    chart('language-chart', insights.languages, 'language', data.total, 'Os idiomas aparecerão depois da importação.');
    recentClassifications(insights.recent);
  }
  document.querySelectorAll('[data-genre-card]').forEach((card) => { card.dataset.genreAccepted = data.counts[card.dataset.genreCard]?.accepted || 0; });
  filterGenres();
  updatePlaylists(data.playlists);
  const panel = document.querySelector('#session-panel');
  if (panel) panel.dataset.running = data.job?.state === 'running' && data.busy ? '1' : '0';
  document.querySelectorAll('[data-session-phase]').forEach((node) => {
    if (node.dataset.sessionPhase === jobPhase(data.job)) node.setAttribute('aria-current', 'step');
    else node.removeAttribute('aria-current');
  });
  const jobState = document.querySelector('#job-state');
  if (jobState) jobState.className = `badge ${data.job?.state === 'done' ? 'success' : data.job?.state === 'interrupted' ? 'suggested' : 'muted'}`;
  event.preventDefault();
});
