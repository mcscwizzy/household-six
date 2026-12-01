import assert from 'node:assert/strict';
import { calendarForm, calendarView } from '../app/static/calendar.js';

const form = calendarForm(null, [], '2027-01-02', null, true);
assert.match(form, /<label class="field">Category<select name="category">/,
  'new calendar events can be assigned a category');
assert.match(form, /<option value="birthday"[^>]*>Birthday<\/option>/,
  'birthday is an available category');
assert.match(form, /<option value="anniversary"[^>]*>Anniversary<\/option>/,
  'anniversary is an available category');

const view = calendarView({ today: '2027-01-02', unscheduled: [], events: [{
  id: 'birthday', title: "Grandma's birthday", category: 'birthday', allDay: true,
  occurrenceStart: '2027-01-02', occurrenceEnd: '2027-01-03', occurrenceDate: '2027-01-02',
}, {
  id: 'school', title: 'First day of school', category: 'school', allDay: true,
  occurrenceStart: '2027-01-02', occurrenceEnd: '2027-01-03', occurrenceDate: '2027-01-02',
}] }, { anchor: '2027-01-02', view: 'agenda', member: '', category: 'birthday' }, [], false);
assert.match(view, /Birthday/, 'calendar event presentation identifies its category');
assert.match(view, /Grandma&#39;s birthday/, 'category filtering retains matching events');
assert.doesNotMatch(view, /First day of school/, 'category filtering hides nonmatching events');

console.log('Calendar category UI checks passed.');
