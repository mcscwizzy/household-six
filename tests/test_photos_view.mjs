import assert from 'node:assert/strict';
import { photosView, startPhotoSlideshow } from '../app/static/photos.js';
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

const hostileText = '<svg onload="window.__photoXss=1"></svg>';
const hostilePhoto = { ...photo, id: hostileText, album: hostileText, caption: hostileText,
  originalName: hostileText, thumbnailUrl: hostileText, imageUrl: hostileText };
const hostileView = photosView({ photos: [hostilePhoto], albums: [hostileText] }, true);
assert.doesNotMatch(hostileView, /<svg onload=/, 'user text and media URLs never become SVG markup');
assert.match(hostileView, /&lt;svg onload=&quot;window\.__photoXss=1&quot;&gt;&lt;\/svg&gt;/,
  'untrusted photo fields are encoded for both text and quoted attribute contexts');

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
