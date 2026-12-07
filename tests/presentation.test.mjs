import assert from 'node:assert/strict';
import test from 'node:test';
import { genreMatches, jobPhase, playlistMatches } from '../app/static/presentation.mjs';

test('busca ignora acentos e combina texto com o estado da playlist', () => {
  const active = { name: 'Modão & Sertanejo', enabled: true, state: 'pending' };
  const paused = { ...active, enabled: false, state: 'synced' };
  assert.equal(playlistMatches(active, ' MODAO ', 'pending'), true);
  assert.equal(playlistMatches(paused, 'modao', 'pending'), false);
  assert.equal(playlistMatches(paused, 'modao', 'paused'), true);
  assert.equal(playlistMatches(active, 'Jazz', 'all'), false);
});

test('playlists sincronizadas e pausadas não aparecem entre as pendentes', () => {
  assert.equal(playlistMatches({ name: 'MPB', enabled: true, state: 'synced' }, '', 'pending'), false);
  assert.equal(playlistMatches({ name: 'MPB', enabled: true, state: 'interrupted' }, '', 'pending'), true);
  assert.equal(playlistMatches({ name: 'MPB', enabled: false, state: 'interrupted' }, '', 'active'), false);
});

test('busca de gênero encontra o subgênero e respeita a presença de músicas', () => {
  const genre = { name: 'Sertanejo Modão Eletronejo Funknejo', count: 3 };
  assert.equal(genreMatches(genre, 'modao', 'populated'), true);
  assert.equal(genreMatches({ ...genre, count: 0 }, 'modao', 'populated'), false);
  assert.equal(genreMatches({ ...genre, count: 0 }, 'modao', 'all'), true);
  assert.equal(genreMatches(genre, 'mpb', 'all'), false);
});

test('a fase visual acompanha a etapa real e não fabrica progresso após interrupção', () => {
  assert.equal(jobPhase(null), null);
  assert.equal(jobPhase({ kind: 'import', state: 'running', stage: 'Preparando' }), null);
  assert.equal(jobPhase({ kind: 'import', state: 'running', stage: 'Importando biblioteca' }), 'import');
  assert.equal(jobPhase({ kind: 'import', state: 'running', stage: 'Consultando dados e classificando' }), 'classify');
  assert.equal(jobPhase({ kind: 'sync', state: 'running' }), 'sync');
  assert.equal(jobPhase({ kind: 'sync', state: 'interrupted' }), null);
  assert.equal(jobPhase({ kind: 'classify', state: 'done' }), null);
});
