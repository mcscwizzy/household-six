import assert from 'node:assert/strict';
import { createThumbnail, photosView, startPhotoSlideshow } from '../app/static/photos.js';
import { wallView } from '../app/static/announcements.js';

const photo = { id: 'one', album: 'Family <script>', caption: 'Park day', accessScope: 'household',
  displayAllowed: true, favorite: false, originalName: 'park.png', sizeBytes: 1200, version: 1,
  thumbnailUrl: '/api/photos/one/thumbnail', imageUrl: '/api/photos/one/image' };
const video = { ...photo, id: 'clip', album: 'Events', caption: 'Birthday clip', originalName: 'party.mp4',
  contentType: 'video/mp4', mediaType: 'video', thumbnailUrl: '/api/photos/clip/thumbnail',
  imageUrl: '/api/photos/clip/image' };
const view = photosView({ photos: [photo], albums: [photo.album], preferences: {
  intervalSeconds: 20, playbackOrder: 'random', version: 2,
} }, true);
assert.ok(view.includes('Family &lt;script&gt;'));
assert.ok(view.includes('Allow this photo on the household display'));
assert.ok(view.includes('Favorites only'));
assert.ok(view.includes('data-photo-edit="one"'));
assert.ok(!view.includes('<script>'));
assert.ok(!photosView({ photos: [photo] }, false).includes('photo-upload'));
const videoGallery = photosView({ photos: [video] }, false);
assert.match(videoGallery, /<video[^>]*controls[^>]*src="\/api\/photos\/clip\/image"/,
  'saved videos have native direct playback in the album');

const originalDocument = Object.getOwnPropertyDescriptor(globalThis, 'document');
const originalCreateObjectURL = URL.createObjectURL;
const originalRevokeObjectURL = URL.revokeObjectURL;
let assignedPreviewUrl = '';
let revokedPreviewUrl = '';
const mp4Bytes = new Uint8Array(32);
mp4Bytes.set([0, 0, 0, 32, 0x66, 0x74, 0x79, 0x70, 0x69, 0x73, 0x6f, 0x6d]);
const webmBytes = new Uint8Array(32);
webmBytes.set([0x1a, 0x45, 0xdf, 0xa3, 0x42, 0x86, 0x81, 0x01]);
const oversizedBoxBytes = new Uint8Array(mp4Bytes);
oversizedBoxBytes[3] = 64;
const extendedMp4Bytes = new Uint8Array(32);
extendedMp4Bytes.set([0, 0, 0, 1, 0x66, 0x74, 0x79, 0x70]);
new DataView(extendedMp4Bytes.buffer).setUint32(12, 32, false);
const oversizedExtendedMp4Bytes = new Uint8Array(extendedMp4Bytes);
new DataView(oversizedExtendedMp4Bytes.buffer).setUint32(12, 64, false);
function localVideoFile(name, type, bytes) {
  return { name, type, size: bytes.length, slice: (start, end) => new Blob([bytes.slice(start, end)]) };
}
const videoFile = localVideoFile('<img src=x onerror=alert(1)>.mp4', 'video/mp4', mp4Bytes);
const webmFile = localVideoFile('clip.webm', 'video/webm', webmBytes);
const spoofedVideoFile = localVideoFile('not-really.mp4', 'video/mp4', new Uint8Array(32).fill(0x89));
const malformedBoxVideoFile = localVideoFile('oversized.mp4', 'video/mp4', oversizedBoxBytes);
const extendedVideoFile = localVideoFile('extended.mp4', 'video/mp4', extendedMp4Bytes);
const oversizedExtendedVideoFile = localVideoFile('oversized-extended.mp4', 'video/mp4', oversizedExtendedMp4Bytes);
const spoofedWebmFile = localVideoFile('not-really.webm', 'video/webm', new Uint8Array(32).fill(0x89));
const previewUrls = [];
class PreviewVideo {
  constructor() { this.listeners = new Map(); this.duration = 2; this.videoWidth = 640; this.videoHeight = 360; }
  addEventListener(type, callback) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(callback);
  }
  removeEventListener(type, callback) { this.listeners.get(type)?.delete(callback); }
  dispatch(type) { for (const callback of this.listeners.get(type) || []) callback(); }
  set src(value) { assignedPreviewUrl = value; queueMicrotask(() => this.dispatch('loadedmetadata')); }
  set currentTime(_value) { queueMicrotask(() => this.dispatch('seeked')); }
  pause() {}
  removeAttribute() {}
  load() {}
}
try {
  Object.defineProperty(globalThis, 'document', { configurable: true, value: {
    createElement: type => type === 'video' ? new PreviewVideo() : {
      width: 0, height: 0, getContext: () => ({ drawImage() {} }),
      toBlob: callback => callback({ size: 128, type: 'image/jpeg' }),
    },
  } });
  URL.createObjectURL = file => {
    assert.ok(file === videoFile || file === webmFile || file === extendedVideoFile
      || file === oversizedExtendedVideoFile,
      'unexpected object URL request for invalid video data');
    const url = `blob:household-six-local-preview-${previewUrls.length}`;
    previewUrls.push(url);
    return url;
  };
  URL.revokeObjectURL = value => { revokedPreviewUrl = value; };
  for (const invalidVideoFile of [spoofedVideoFile, malformedBoxVideoFile, oversizedExtendedVideoFile,
    spoofedWebmFile]) {
    await assert.rejects(createThumbnail(invalidVideoFile), /container/i,
      'invalid container bytes must be rejected before creating a decoder object URL');
  }
  assert.deepEqual(previewUrls, [], 'invalid container bytes never reach video decoding');
  const thumbnail = await createThumbnail(videoFile);
  assert.equal(thumbnail.size, 128);
  assert.equal(assignedPreviewUrl, previewUrls[0],
    'temporary video decoding uses the browser-created local object URL, not the upload filename');
  assert.equal(revokedPreviewUrl, assignedPreviewUrl,
    'the temporary local object URL is revoked after the thumbnail is created');
  const webmThumbnail = await createThumbnail(webmFile);
  assert.equal(webmThumbnail.size, 128, 'validated WebM also gets a bounded thumbnail');
  assert.equal(assignedPreviewUrl, previewUrls[1], 'validated WebM reaches the browser decoder');
  assert.equal(revokedPreviewUrl, assignedPreviewUrl, 'the WebM object URL is revoked after decoding');
  const extendedThumbnail = await createThumbnail(extendedVideoFile);
  assert.equal(extendedThumbnail.size, 128, 'valid extended-size MP4 boxes remain supported');
  assert.equal(assignedPreviewUrl, previewUrls[2], 'valid extended-size MP4 reaches the browser decoder');
  assert.equal(revokedPreviewUrl, assignedPreviewUrl, 'the extended MP4 object URL is revoked after decoding');
} finally {
  URL.createObjectURL = originalCreateObjectURL;
  URL.revokeObjectURL = originalRevokeObjectURL;
  if (originalDocument) Object.defineProperty(globalThis, 'document', originalDocument);
  else delete globalThis.document;
}

const hostileText = '<svg onload="window.__photoXss=1"></svg>';
const hostilePhoto = { ...photo, id: hostileText, album: hostileText, caption: hostileText,
  originalName: hostileText, thumbnailUrl: hostileText, imageUrl: hostileText };
const hostileView = photosView({ photos: [hostilePhoto], albums: [hostileText] }, true);
assert.doesNotMatch(hostileView, /<svg onload=/, 'user text and media URLs never become SVG markup');
assert.match(hostileView, /&lt;svg onload=&quot;window\.__photoXss=1&quot;&gt;&lt;\/svg&gt;/,
  'untrusted photo fields are encoded for both text and quoted attribute contexts');

const hostileVersionView = photosView({
  photos: [{ ...photo, version: hostileText }],
  preferences: { intervalSeconds: hostileText, playbackOrder: 'sequential', version: hostileText },
}, true);
assert.doesNotMatch(hostileVersionView, /<svg onload=/,
  'photo versions and slideshow settings are encoded before entering HTML attributes');

const hostileUrls = { ...photo, thumbnailUrl: 'javascript:alert(1)', imageUrl: '//outside.example/track' };
const safeGalleryUrls = photosView({ photos: [hostileUrls] }, false);
assert.match(safeGalleryUrls, /src="\/api\/photos\/one\/thumbnail"/,
  'gallery thumbnails use the fixed same-origin photo route');
assert.doesNotMatch(safeGalleryUrls, /javascript:|outside\.example/,
  'gallery rendering ignores response-provided media URLs');

const now = new Date('2026-12-01T18:30:00Z');
const wall = wallView({ wallPreferences: { enabledWidgets: ['photos'], showClock: true, showCalendar: true,
  screensaverEnabled: true }, appointments: [], chores: [], meals: [] }, { items: [] }, 'Home', 'America/Chicago', now,
{ photos: [photo], preferences: { intervalSeconds: 20, playbackOrder: 'random' } });
assert.ok(wall.includes('wall-photo-stage'));
assert.ok(wall.includes('data-photo-order="random"'));
assert.ok(wall.includes('/api/photos/one/thumbnail'));
assert.ok(wall.includes('Park day'));
const videoWall = wallView({ wallPreferences: { enabledWidgets: ['photos'] }, appointments: [], chores: [], meals: [] },
  { items: [] }, 'Home', 'America/Chicago', now, { photos: [video], preferences: { intervalSeconds: 20 } });
assert.match(videoWall, /<video[^>]*src="\/api\/photos\/clip\/image"[^>]*playsinline[^>]*muted/,
  'approved videos use muted inline playback on the household display');
const unsafeWall = wallView({ wallPreferences: { enabledWidgets: ['photos'] }, appointments: [], chores: [], meals: [] },
  { items: [] }, 'Home', 'America/Chicago', now, { photos: [hostileUrls] });
assert.match(unsafeWall, /src="\/api\/photos\/one\/thumbnail"/,
  'wall display thumbnails use the fixed same-origin photo route');
assert.doesNotMatch(unsafeWall, /javascript:|outside\.example/,
  'wall display ignores response-provided media URLs');

const realSetInterval = globalThis.setInterval;
let tick;
let delay;
globalThis.setInterval = (callback, milliseconds) => { tick = callback; delay = milliseconds; return 17; };
try {
  let playCount = 0;
  const onlyVideo = { hidden: false, querySelector: () => ({ play: () => { playCount += 1; return Promise.resolve(); },
    pause() {}, currentTime: 0 }) };
  assert.equal(startPhotoSlideshow({ querySelectorAll: () => [onlyVideo] }, 10), null,
    'a single approved video plays without starting an interval');
  assert.equal(playCount, 1);
  const slides = [{ hidden: false, querySelector: () => null }, { hidden: true, querySelector: () => null }, { hidden: true, querySelector: () => null }];
  const timer = startPhotoSlideshow({ querySelectorAll: () => slides }, 2, 'sequential');
  assert.equal(timer, 17);
  assert.equal(delay, 5000, 'interval is bounded to five seconds');
  tick();
  assert.deepEqual(slides.map(slide => slide.hidden), [true, false, true]);
  const randomSlides = [{ hidden: false, querySelector: () => null }, { hidden: true, querySelector: () => null }, { hidden: true, querySelector: () => null }];
  startPhotoSlideshow({ querySelectorAll: () => randomSlides }, 10, 'random', () => 0);
  assert.deepEqual(randomSlides.map(slide => slide.hidden), [true, false, true], 'random order shuffles the first slide deterministically');
} finally {
  globalThis.setInterval = realSetInterval;
}

console.log('Photo album, safe rendering and slideshow checks passed.');
