import assert from 'node:assert/strict';
import { wallView } from '../app/static/announcements.js';

const household = 'Display test home';
const timezone = 'America/Chicago';
const now = new Date('2026-12-01T18:30:00Z'); // 12:30 p.m. in Chicago.
const preferences = {
  enabledWidgets: ['appointments', 'chores', 'meals', 'announcements'],
  showClock: true, showCalendar: true, screensaverEnabled: true,
  displayStart: null, displayEnd: null, quietStart: null, quietEnd: null,
};
const dashboard = {
  wallPreferences: preferences,
  appointments: [{ title: 'Dentist visit' }],
  scheduledChores: [{ title: 'Unload dishwasher', status: 'open' }],
  chores: [], meals: [{ title: 'Vegetable soup' }],
};
const announcements = { items: [{ title: 'Library books due', pinned: true }] };

const full = wallView(dashboard, announcements, household, timezone, now);
for (const text of ['Dentist visit', 'Unload dishwasher', 'Vegetable soup', 'Library books due']) {
  assert.ok(full.includes(text), `default display includes ${text}`);
}
assert.match(full, /class="wall-clock"/);
assert.match(full, /class="wall-date"/);

const filtered = wallView({ ...dashboard, wallPreferences: {
  ...preferences, enabledWidgets: ['chores'], showClock: false,
} }, announcements, household, timezone, now);
assert.ok(filtered.includes('Unload dishwasher'));
assert.ok(!filtered.includes('Dentist visit'));
assert.ok(!filtered.includes('Library books due'));
assert.ok(!filtered.includes('wall-clock'));
assert.match(filtered, /class="wall-date"/);

const paused = wallView({ ...dashboard, wallPreferences: {
  ...preferences, displayStart: '13:00', displayEnd: '22:00',
} }, announcements, household, timezone, now);
assert.match(paused, /wall-screensaver/);
assert.ok(!paused.includes('Dentist visit'));
assert.ok(!paused.includes('Library books due'));
assert.match(paused, /wall-clock/);

const overnightActive = wallView({ ...dashboard, wallPreferences: {
  ...preferences, displayStart: '22:00', displayEnd: '06:00',
} }, announcements, household, timezone,
  new Date('2026-12-02T04:00:00Z')); // 10 p.m. in Chicago.
assert.ok(overnightActive.includes('Dentist visit'), 'overnight schedule includes its start boundary');
const overnightEnd = wallView({ ...dashboard, wallPreferences: {
  ...preferences, displayStart: '22:00', displayEnd: '06:00',
} }, announcements, household, timezone, new Date('2026-12-02T12:00:00Z'));
assert.ok(!overnightEnd.includes('Dentist visit'), 'overnight schedule excludes its end boundary');

const quiet = wallView({ ...dashboard, wallPreferences: {
  ...preferences, quietStart: '12:00', quietEnd: '13:00',
} }, announcements, household, timezone, now);
assert.match(quiet, /wall-screensaver/);
assert.ok(!quiet.includes('Vegetable soup'));
const malformedQuiet = wallView({ ...dashboard, wallPreferences: {
  ...preferences, quietStart: '21:00', quietEnd: null,
} }, announcements, household, timezone, now);
assert.match(malformedQuiet, /wall-screensaver/, 'malformed quiet hours fail closed');

const blank = wallView({ ...dashboard, wallPreferences: {
  ...preferences, displayStart: '13:00', displayEnd: '22:00', screensaverEnabled: false,
} }, announcements, household, timezone, now);
assert.match(blank, /wall-inactive/);
assert.ok(!blank.includes('Dentist visit'));

console.log('Wall display widget, overlay, schedule, quiet-hour and screensaver checks passed.');
