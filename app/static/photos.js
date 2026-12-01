import { escapeHtml as h } from './html.js';

function scopeSelect(value = 'household') {
  return `<select name="accessScope"><option value="household" ${value === 'household' ? 'selected' : ''}>Household members</option>
    <option value="adults" ${value === 'adults' ? 'selected' : ''}>Adults only</option></select>`;
}

export function photosView(data, canManage, query = '', album = '', favoritesOnly = false) {
  const photos = data?.photos || [];
  const preferences = data?.preferences || { intervalSeconds: 10, playbackOrder: 'sequential', version: 0 };
  return `<header class="greeting"><div><div class="eyebrow">Local family album</div><h1>Photos</h1>
    <p class="subtle">Photos stay on this household server. Only approved household photos appear on the shared display.</p></div></header>
    <form class="card photo-search" id="photo-search"><label class="field">Search albums, captions or file names<input name="q" maxlength="120" value="${h(query)}"></label>
      <label class="field">Album<select name="album"><option value="">All albums</option>${(data?.albums || []).map(value => `<option value="${h(value)}" ${value === album ? 'selected' : ''}>${h(value)}</option>`).join('')}</select></label>
      <label class="checkbox-field"><input type="checkbox" name="favoritesOnly" ${favoritesOnly ? 'checked' : ''}> Favorites only</label><button class="secondary">Search photos</button></form>
    ${canManage ? `<form class="card form photo-form" id="photo-upload"><h2>Add photos</h2><label class="field">Album<input name="album" maxlength="80" value="Family" required></label>
      <label class="field">Caption<input name="caption" maxlength="500" placeholder="Add a caption (optional)"></label>
      <label class="field">Access${scopeSelect()}</label><label class="checkbox-field"><input type="checkbox" name="displayAllowed"> Allow this photo on the household display</label>
      <label class="field">Image files<input name="files" type="file" accept="image/png,image/jpeg,image/webp" multiple required>
        <span class="item-detail">PNG, JPEG or WebP · up to 10 MB per photo. Thumbnails are created on this device.</span></label>
      <button class="primary">Upload photos</button></form>
      <form class="card form photo-form" id="photo-preferences-form"><h2>Household slideshow</h2>
        <label class="field">Slide interval in seconds<input type="number" name="intervalSeconds" min="5" max="300" step="1" value="${preferences.intervalSeconds}" required></label>
        <label class="field">Playback order<select name="playbackOrder"><option value="sequential" ${preferences.playbackOrder === 'sequential' ? 'selected' : ''}>Sequential</option><option value="random" ${preferences.playbackOrder === 'random' ? 'selected' : ''}>Random</option></select></label>
        <input type="hidden" name="expectedVersion" value="${preferences.version}"><button class="secondary">Save slideshow settings</button></form>` : ''}
    <section class="photo-list"><h2>Saved photos</h2>${photos.length ? `<div class="photo-grid">${photos.map(photo => `<article class="card photo-card">
      <img class="photo-thumbnail" src="${h(photo.thumbnailUrl)}" alt="${h(photo.caption || `Photo in ${photo.album}`)}" loading="lazy">
      <div class="photo-caption"><strong>${h(photo.caption || photo.album)}</strong><div class="item-detail">${h(photo.album)} · ${h(photo.originalName)} · ${Math.max(1, Math.ceil(photo.sizeBytes / 1024))} KB</div>
        <div class="actions"><span class="badge">${photo.accessScope === 'adults' ? 'Adults only' : 'Household'}</span>${photo.displayAllowed ? '<span class="badge">Display approved</span>' : ''}${photo.favorite ? '<span class="badge">Favorite</span>' : ''}</div></div>
      ${canManage ? `<details data-panel="photo-edit-${h(photo.id)}"><summary>Edit photo</summary><form class="form photo-form" data-photo-edit="${h(photo.id)}">
        <input type="hidden" name="expectedVersion" value="${photo.version}"><label class="field">Album<input name="album" maxlength="80" value="${h(photo.album)}" required></label>
        <label class="field">Caption<input name="caption" maxlength="500" value="${h(photo.caption)}"></label><label class="field">Access${scopeSelect(photo.accessScope)}</label>
        <label class="checkbox-field"><input type="checkbox" name="displayAllowed" ${photo.displayAllowed ? 'checked' : ''}> Allow on household display</label>
        <label class="checkbox-field"><input type="checkbox" name="favorite" ${photo.favorite ? 'checked' : ''}> Favorite</label><button class="secondary">Save photo details</button></form>
        <button class="secondary danger" data-photo-archive="${h(photo.id)}" data-version="${photo.version}">Archive photo</button></details>` : ''}
      </article>`).join('')}</div>` : '<p class="empty">No photos match these filters.</p>'}</section>`;
}

export async function createThumbnail(file) {
  if (!file || file.size < 1 || file.size > 10 * 1024 * 1024
      || !['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
    throw new Error('Choose a PNG, JPEG or WebP photo up to 10 MB.');
  }
  if (typeof createImageBitmap !== 'function') throw new Error('This browser cannot prepare a safe photo thumbnail.');
  const bitmap = await createImageBitmap(file);
  try {
    if (!bitmap.width || !bitmap.height || bitmap.width * bitmap.height > 20_000_000) {
      throw new Error('The photo dimensions are too large.');
    }
    const scale = Math.min(1, 512 / bitmap.width, 512 / bitmap.height);
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const context = canvas.getContext('2d', { alpha: false });
    if (!context) throw new Error('This browser could not prepare the photo thumbnail.');
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const thumbnail = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.78));
    if (!thumbnail || thumbnail.size < 1 || thumbnail.size > 256 * 1024) {
      throw new Error('This photo could not be reduced to a small thumbnail.');
    }
    return thumbnail;
  } finally {
    bitmap.close?.();
  }
}

export function startPhotoSlideshow(stage, intervalSeconds, order = 'sequential', random = Math.random) {
  if (!stage) return null;
  const slides = [...stage.querySelectorAll('[data-photo-slide]')];
  if (slides.length < 2) return null;
  const indexes = slides.map((_, index) => index);
  if (order === 'random') {
    for (let index = indexes.length - 1; index > 0; index -= 1) {
      const target = Math.floor(random() * (index + 1));
      [indexes[index], indexes[target]] = [indexes[target], indexes[index]];
    }
  }
  let position = 0;
  const show = () => slides.forEach((slide, index) => { slide.hidden = index !== indexes[position]; });
  show();
  return setInterval(() => { position = (position + 1) % indexes.length; show(); }, Math.max(5, Math.min(300, intervalSeconds)) * 1000);
}
