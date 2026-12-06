import { escapeHtml as h } from './html.js';

export function photoMediaPath(id, rendition) {
  if (typeof id !== 'string' || !/^[A-Za-z0-9_-]{1,64}$/.test(id)
      || !['image', 'thumbnail'].includes(rendition)) return '';
  return `/api/photos/${encodeURIComponent(id)}/${rendition}`;
}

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
    ${canManage ? `<form class="card form photo-form" id="photo-upload"><h2>Add photos and videos</h2><label class="field">Album<input name="album" maxlength="80" value="Family" required></label>
      <label class="field">Caption<input name="caption" maxlength="500" placeholder="Add a caption (optional)"></label>
      <label class="field">Access${scopeSelect()}</label><label class="checkbox-field"><input type="checkbox" name="displayAllowed"> Allow this photo on the household display</label>
      <label class="field">Photo and video files<input name="files" type="file" accept="image/png,image/jpeg,image/webp,video/mp4,video/webm" multiple required>
        <span class="item-detail">PNG, JPEG or WebP up to 10 MB; MP4 or WebM up to 25 MB. Thumbnails are created on this device; videos play without transcoding.</span></label>
      <button class="primary">Upload media</button></form>
      <form class="card form photo-form" id="photo-preferences-form"><h2>Household slideshow</h2>
        <label class="field">Slide interval in seconds<input type="number" name="intervalSeconds" min="5" max="300" step="1" value="${h(preferences.intervalSeconds)}" required></label>
        <label class="field">Playback order<select name="playbackOrder"><option value="sequential" ${preferences.playbackOrder === 'sequential' ? 'selected' : ''}>Sequential</option><option value="random" ${preferences.playbackOrder === 'random' ? 'selected' : ''}>Random</option></select></label>
        <input type="hidden" name="expectedVersion" value="${h(preferences.version)}"><button class="secondary">Save slideshow settings</button></form>` : ''}
    <section class="photo-list"><h2>Saved photos</h2>${photos.length ? `<div class="photo-grid">${photos.map(photo => {
      const thumbnailUrl = h(photoMediaPath(photo.id, 'thumbnail'));
      const imageUrl = h(photoMediaPath(photo.id, 'image'));
      return `<article class="card photo-card">
      ${photo.mediaType === 'video' ? `<video class="photo-thumbnail" controls playsinline preload="none" poster="${thumbnailUrl}" src="${imageUrl}" aria-label="${h(photo.caption || `Video in ${photo.album}`)}"></video>`
        : `<img class="photo-thumbnail" src="${thumbnailUrl}" alt="${h(photo.caption || `Photo in ${photo.album}`)}" loading="lazy">`}
      <div class="photo-caption"><strong>${h(photo.caption || photo.album)}</strong><div class="item-detail">${h(photo.album)} · ${h(photo.originalName)} · ${Math.max(1, Math.ceil(photo.sizeBytes / 1024))} KB</div>
        <div class="actions"><span class="badge">${photo.accessScope === 'adults' ? 'Adults only' : 'Household'}</span>${photo.displayAllowed ? '<span class="badge">Display approved</span>' : ''}${photo.favorite ? '<span class="badge">Favorite</span>' : ''}</div></div>
      ${canManage ? `<details data-panel="photo-edit-${h(photo.id)}"><summary>Edit photo</summary><form class="form photo-form" data-photo-edit="${h(photo.id)}">
        <input type="hidden" name="expectedVersion" value="${h(photo.version)}"><label class="field">Album<input name="album" maxlength="80" value="${h(photo.album)}" required></label>
        <label class="field">Caption<input name="caption" maxlength="500" value="${h(photo.caption)}"></label><label class="field">Access${scopeSelect(photo.accessScope)}</label>
        <label class="checkbox-field"><input type="checkbox" name="displayAllowed" ${photo.displayAllowed ? 'checked' : ''}> Allow on household display</label>
        <label class="checkbox-field"><input type="checkbox" name="favorite" ${photo.favorite ? 'checked' : ''}> Favorite</label><button class="secondary">Save photo details</button></form>
        <button class="secondary danger" data-photo-archive="${h(photo.id)}" data-version="${h(photo.version)}">Archive photo</button></details>` : ''}
      </article>`;
    }).join('')}</div>` : '<p class="empty">No photos match these filters.</p>'}</section>`;
}

export async function createThumbnail(file) {
  if (!file || file.size < 1) throw new Error('Choose a supported photo or video.');
  if (['video/mp4', 'video/webm'].includes(file.type)) {
    if (file.size > 25 * 1024 * 1024) throw new Error('Choose an MP4 or WebM video up to 25 MB.');
    if (!await supportedVideoContainer(file)) {
      throw new Error('The selected video container could not be validated.');
    }
    return videoThumbnail(file);
  }
  if (file.size > 10 * 1024 * 1024 || !['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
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

function waitForVideoEvent(video, eventName) {
  return new Promise((resolve, reject) => {
    let timeout;
    const finish = (callback, value) => {
      clearTimeout(timeout);
      video.removeEventListener(eventName, loaded);
      video.removeEventListener('error', failed);
      callback(value);
    };
    const loaded = () => finish(resolve);
    const failed = () => finish(reject, new Error('This browser could not read the selected video.'));
    video.addEventListener(eventName, loaded, { once: true });
    video.addEventListener('error', failed, { once: true });
    timeout = setTimeout(() => finish(reject, new Error('The selected video took too long to load.')), 15000);
  });
}

async function canvasThumbnail(canvas) {
  const thumbnail = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.78));
  if (!thumbnail || thumbnail.size < 1 || thumbnail.size > 256 * 1024) {
    throw new Error('This media could not be reduced to a small thumbnail.');
  }
  return thumbnail;
}

async function supportedVideoContainer(file) {
  if (!file || !Number.isSafeInteger(file.size) || typeof file.slice !== 'function') return false;
  try {
    const header = new Uint8Array(await file.slice(0, 16).arrayBuffer());
    if (file.type === 'video/mp4') {
      if (file.size < 16 || header.length < 16
          || header[4] !== 0x66 || header[5] !== 0x74 || header[6] !== 0x79 || header[7] !== 0x70) {
        return false;
      }
      const box = new DataView(header.buffer, header.byteOffset, header.byteLength);
      const boxSize = box.getUint32(0, false);
      if (boxSize === 0) return true;
      if (boxSize === 1) {
        const extendedHigh = box.getUint32(8, false);
        const extendedLow = box.getUint32(12, false);
        return extendedHigh === 0 && extendedLow >= 16 && extendedLow <= file.size;
      }
      return boxSize >= 16 && boxSize <= file.size;
    }
    return file.type === 'video/webm' && file.size >= 8 && header.length >= 8
      && header[0] === 0x1a && header[1] === 0x45 && header[2] === 0xdf && header[3] === 0xa3;
  } catch {
    return false;
  }
}

async function videoThumbnail(file) {
  if (typeof document === 'undefined' || typeof URL?.createObjectURL !== 'function') {
    throw new Error('This browser cannot prepare a video thumbnail.');
  }
  const video = document.createElement('video');
  const source = URL.createObjectURL(file);
  video.muted = true;
  video.playsInline = true;
  video.preload = 'metadata';
  try {
    const metadata = waitForVideoEvent(video, 'loadedmetadata');
    video.src = source;
    await metadata;
    if (!Number.isFinite(video.duration) || video.duration <= 0
        || !video.videoWidth || !video.videoHeight || video.videoWidth * video.videoHeight > 20_000_000) {
      throw new Error('Choose a video with a valid frame.');
    }
    const seeked = waitForVideoEvent(video, 'seeked');
    video.currentTime = Math.min(1, video.duration / 2);
    await seeked;
    const scale = Math.min(1, 512 / video.videoWidth, 512 / video.videoHeight);
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
    const context = canvas.getContext('2d', { alpha: false });
    if (!context) throw new Error('This browser could not prepare a video thumbnail.');
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    return await canvasThumbnail(canvas);
  } finally {
    video.pause();
    video.removeAttribute('src');
    video.load();
    URL.revokeObjectURL(source);
  }
}

export function startPhotoSlideshow(stage, intervalSeconds, order = 'sequential', random = Math.random) {
  if (!stage) return null;
  const slides = [...stage.querySelectorAll('[data-photo-slide]')];
  if (slides.length < 1) return null;
  const indexes = slides.map((_, index) => index);
  if (order === 'random') {
    for (let index = indexes.length - 1; index > 0; index -= 1) {
      const target = Math.floor(random() * (index + 1));
      [indexes[index], indexes[target]] = [indexes[target], indexes[index]];
    }
  }
  let position = 0;
  const show = () => slides.forEach((slide, index) => {
    const hidden = index !== indexes[position];
    slide.hidden = hidden;
    const video = slide.querySelector?.('video');
    if (!video) return;
    if (hidden) {
      video.pause();
      video.currentTime = 0;
    } else {
      const playback = video.play();
      playback?.catch?.(() => {});
    }
  });
  show();
  if (slides.length < 2) return null;
  return setInterval(() => { position = (position + 1) % indexes.length; show(); }, Math.max(5, Math.min(300, intervalSeconds)) * 1000);
}
