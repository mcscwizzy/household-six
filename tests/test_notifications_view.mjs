import assert from 'node:assert/strict';
import { notificationsView, reminderDueAt } from '../app/static/notifications.js';

const reminders = [
  { id: 'manual-1', title: 'School pickup', body: '', category: 'calendar', dueAt: '2027-03-04T16:00:00+00:00',
    recurrence: 'weekly', interval: 1, memberIds: ['adult'], state: 'active', version: 1, createdBy: 'owner', editable: true },
  { id: 'generated-1', title: 'Bill due: Electricity', body: '', category: 'budget.obligation', dueAt: '2027-03-05T16:00:00+00:00',
    recurrence: 'once', interval: 1, memberIds: ['owner'], state: 'active', version: 1, createdBy: 'owner', editable: false },
  { id: 'child-1', title: 'Pack my bag', body: '', category: 'habit', dueAt: '2027-03-06T16:00:00+00:00',
    recurrence: 'daily', interval: 1, memberIds: ['child'], state: 'active', version: 1, createdBy: 'child', editable: true },
];
const data = { notifications: [], unreadCount: 0, reminders,
  preferences: { enabled: true, quietStart: null, quietEnd: null, timezone: 'UTC' } };
const members = [
  { id: 'owner', display_name: 'Owner', role: 'owner' },
  { id: 'adult', display_name: 'Adult', role: 'adult' },
  { id: 'child', display_name: 'Child', role: 'child' },
];

const adultView = notificationsView(data, 'owner', members, 'owner');
const adultEditingView = notificationsView(data, 'owner', members, 'owner', 'manual-1');
assert.match(adultView, /data-reminder-edit="manual-1"/, 'an adult can edit a manual reminder');
assert.doesNotMatch(adultView, /data-reminder-edit="generated-1"/, 'a generated reminder stays source-managed');
assert.match(adultEditingView, /data-original-due-at="2027-03-04T16:00:00\+00:00"/,
  'the editor carries the exact original timestamp for unchanged saves');
assert.match(adultEditingView, /data-initial-due-local=/, 'the editor remembers its initial local date field');
const ambiguousInstant = '2027-11-07T07:30:42.125000+00:00';
assert.equal(reminderDueAt('2027-11-07T01:30', '2027-11-07T01:30', ambiguousInstant), ambiguousInstant,
  'an unchanged ambiguous fall-back time keeps its exact original instant and precision');
assert.equal(reminderDueAt('2027-11-08T01:30', '2027-11-07T01:30', ambiguousInstant),
  new Date('2027-11-08T01:30').toISOString(), 'a changed local datetime is converted from the edited value');
const childView = notificationsView(data, 'child', members, 'child');
assert.match(childView, /data-reminder-edit="child-1"/, 'a child can edit their own personal reminder');
assert.doesNotMatch(childView, /data-reminder-edit="manual-1"/, 'a child cannot edit an adult-created reminder');

console.log('Reminder editing controls respect manual-source and member ownership.');
