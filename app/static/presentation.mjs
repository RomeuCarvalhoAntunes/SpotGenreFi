// Regras de apresentação independentes do DOM, compartilhadas pelos painéis.
export function searchText(value) {
  return String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase('pt-BR').trim();
}

export function playlistMatches(item, query, filter) {
  if (!searchText(item.name).includes(searchText(query))) return false;
  if (filter === 'active') return item.enabled;
  if (filter === 'paused') return !item.enabled;
  if (filter === 'pending') return item.enabled && item.state !== 'synced';
  return true;
}

export function genreMatches(item, query, filter) {
  return searchText(item.name).includes(searchText(query)) && (filter !== 'populated' || item.count > 0);
}

export function jobPhase(job) {
  if (!job || job.state !== 'running') return null;
  if (job.kind === 'import') {
    if (job.stage?.startsWith('Importando')) return 'import';
    return job.stage?.includes('classificando') ? 'classify' : null;
  }
  return job.kind;
}
