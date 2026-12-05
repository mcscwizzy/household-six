import assert from 'node:assert/strict';
import { calendarEvent, calendarForm, calendarView } from '../app/static/calendar.js';

const form = calendarForm(null, [], '2027-01-02', null, true);
assert.match(form, /<label class="field">Category<select name="category">/,
  'new calendar events can be assigned a category');
assert.match(form, /<option value="birthday"[^>]*>Birthday<\/option>/,
  'birthday is an available category');
assert.match(form, /<option value="anniversary"[^>]*>Anniversary<\/option>/,
  'anniversary is an available category');
assert.match(form, /<option value="maintenance"[^>]*>Maintenance<\/option>/,
  'maintenance is available as a calendar category');
assert.match(form, /Calendar<select name="calendarId">/,
  'event forms can select a household calendar');

const calendars = [
  { id: 'family-calendar', name: 'Family', color: '#78937D', isDefault: true },
  { id: 'school-calendar', name: 'School', color: '#54768C', isDefault: false },
];
const schoolForm = calendarForm(null, [], '2027-01-02', null, true, calendars, 'school-calendar');
assert.match(schoolForm, /<option value="school-calendar" selected>School<\/option>/,
  'new events default to the selected calendar');

const view = calendarView({ today: '2027-01-02', unscheduled: [], calendars, events: [{
  id: 'birthday', title: "Grandma's birthday", category: 'birthday', allDay: true,
  occurrenceStart: '2027-01-02', occurrenceEnd: '2027-01-03', occurrenceDate: '2027-01-02',
}, {
  id: 'school', title: 'First day of school', category: 'school', allDay: true,
  occurrenceStart: '2027-01-02', occurrenceEnd: '2027-01-03', occurrenceDate: '2027-01-02',
}] }, { anchor: '2027-01-02', view: 'agenda', member: '', category: 'birthday' }, [], false);
assert.match(view, /Birthday/, 'calendar event presentation identifies its category');
assert.match(view, /Grandma&#39;s birthday/, 'category filtering retains matching events');
assert.doesNotMatch(view, /First day of school/, 'category filtering hides nonmatching events');
assert.match(view, /Show calendar<select id="calendar-collection">/,
  'calendar view exposes a calendar filter');

const maintenanceEvent = { id: 'maintenance:filter', sourceType: 'maintenance', sourceId: 'filter',
  title: 'Replace furnace filter', category: 'maintenance', readOnly: true, allDay: true,
  occurrenceStart: '2027-01-02', occurrenceEnd: '2027-01-03', occurrenceDate: '2027-01-02' };
const maintenanceView = calendarView({ today: '2027-01-02', unscheduled: [], calendars,
  events: [maintenanceEvent] },
  { anchor: '2027-01-02', view: 'agenda', member: '', category: 'maintenance', calendarId: '' }, [], true);
assert.match(maintenanceView, /Maintenance/, 'maintenance due dates have a distinct calendar label');
assert.match(maintenanceView, /Replace furnace filter/, 'maintenance entries appear in the calendar view');
assert.doesNotMatch(maintenanceView, /data-calendar-edit="maintenance:filter"/,
  'maintenance schedule changes remain owned by the maintenance module');

const subscriptionState = { enabled: true, subscriptions: [{
  id: 'feed-1', name: 'School calendar', calendarId: 'school-calendar', calendarName: 'School',
  status: 'error', safeErrorCode: 'unsafe_destination', lastSyncAt: '2026-12-02T15:00:00+00:00',
  nextSyncAt: '2026-12-02T15:05:00+00:00',
}, {
  id: 'feed-2', name: 'Sports calendar', calendarId: 'school-calendar', calendarName: 'School',
  status: 'synced', safeErrorCode: '', lastSyncAt: '2026-12-02T15:00:00+00:00',
  nextSyncAt: '2026-12-02T15:05:00+00:00',
}] };
const subscribedEvent = { id: 'source-event', title: 'School pickup', readOnly: true, allDay: true,
  occurrenceStart: '2027-01-02', occurrenceEnd: '2027-01-03', occurrenceDate: '2027-01-02' };
const subscribed = calendarView({ today: '2027-01-02', unscheduled: [], calendars, events: [subscribedEvent] },
  { anchor: '2027-01-02', view: 'agenda', member: '', category: '', calendarId: '' }, [], true, subscriptionState);
assert.match(subscribed, /Calendar subscriptions/,
  'adult calendar view offers the subscriptions panel when enabled');
assert.match(subscribed, /School calendar/);
assert.match(subscribed, /Last sync/);
assert.match(subscribed, /Next sync/);
assert.match(subscribed, /Public destination rejected/,
  'subscription errors use a fixed safe label');
assert.match(subscribed, /data-calendar-subscription-sync="feed-1"/);
assert.match(subscribed, /Read-only/);
assert.doesNotMatch(subscribed, /data-calendar-edit="source-event"/,
  'source-owned events have no edit action');
assert.doesNotMatch(subscribed, /data-calendar-delete/,
  'source-owned events have no delete action');
assert.doesNotMatch(subscribed, /source_url|private-value|value="https:\/\//,
  'saved source URLs are never rendered');
const childCalendar = calendarView({ today: '2027-01-02', unscheduled: [], calendars, events: [subscribedEvent] },
  { anchor: '2027-01-02', view: 'agenda', member: '', category: '', calendarId: '' }, [], false, subscriptionState);
assert.doesNotMatch(childCalendar, /Read-only calendar subscriptions|data-calendar-subscription-sync/,
  'children do not see subscription management controls');
const displayCalendar = calendarView({ today: '2027-01-02', unscheduled: [], calendars, events: [subscribedEvent] },
  { anchor: '2027-01-02', view: 'agenda', member: '', category: '', calendarId: '' }, [], false, subscriptionState);
assert.doesNotMatch(displayCalendar, /Read-only calendar subscriptions|data-calendar-subscription-sync/,
  'read-only display accounts do not see subscription management controls');
const busyCalendar = calendarView({ today: '2027-01-02', unscheduled: [], calendars, events: [] },
  { anchor: '2027-01-02', view: 'agenda', member: '', category: '', calendarId: '' }, [], true,
  { ...subscriptionState, saving: true, busyId: 'feed-1' });
assert.match(busyCalendar, /data-calendar-subscription-sync="feed-2"[^>]*disabled/,
  'all feed actions are disabled while a different feed operation is in progress');
assert.match(busyCalendar, /<button class="secondary" disabled>Add calendar source<\/button>/,
  'adding a feed is disabled while another subscription request is in progress');

const caldavState = { enabled: true, icsEnabled: true, caldavEnabled: true, subscriptions: [{
  id: 'caldav-1', name: 'iCloud family', sourceType: 'caldav', calendarId: 'family-calendar',
  calendarName: 'Family', status: 'pending', safeErrorCode: '', lastSyncAt: '', nextSyncAt: '',
}] };
const caldavCalendar = calendarView({ today: '2027-01-02', unscheduled: [], calendars, events: [] },
  { anchor: '2027-01-02', view: 'agenda', member: '', category: '', calendarId: '' }, [], true, caldavState);
assert.match(caldavCalendar, /option value="caldav">CalDAV account/,
  'CalDAV appears as an optional read-only source only when server configuration enables it');
assert.match(caldavCalendar, /data-caldav-credentials hidden/,
  'CalDAV credentials stay hidden until that source type is selected');
assert.match(caldavCalendar, /type="password" name="appPassword"/,
  'CalDAV app passwords use a password input');
assert.match(caldavCalendar, /Apple Account email[\s\S]*two-factor authentication/,
  'iCloud setup explains the account name and app-specific password prerequisites');
assert.match(caldavCalendar, /Find calendars on this server/,
  'iCloud setup directs adults through the existing collection discovery flow');
assert.match(caldavCalendar, /support\.apple\.com\/en-us\/102654/,
  'iCloud setup links to Apple’s app-specific password instructions');
assert.match(caldavCalendar, /data-caldav-discover[^>]*hidden/,
  'CalDAV discovery is an explicit action and starts hidden until the provider is selected');
assert.match(caldavCalendar, /data-caldav-discovery[\s\S]*hidden/,
  'discovered provider URLs are not displayed until a successful discovery request');
assert.match(caldavCalendar, /CalDAV · read-only/,
  'provider cards distinguish read-only CalDAV from local calendars');
assert.doesNotMatch(caldavCalendar, /secret-app-password/,
  'provider credentials are never rendered back into the page');
const caldavDisabled = calendarView({ today: '2027-01-02', unscheduled: [], calendars, events: [] },
  { anchor: '2027-01-02', view: 'agenda', member: '', category: '', calendarId: '' }, [], true,
  { ...caldavState, caldavEnabled: false });
assert.doesNotMatch(caldavDisabled, /option value="caldav"|data-caldav-credentials/,
  'disabled CalDAV is not offered by the interface');

const writableCalendar = calendarView({ today: '2027-01-02', unscheduled: [], calendars, events: [] },
  { anchor: '2027-01-02', view: 'agenda', member: '', category: '', calendarId: '' }, [], true, {
    ...caldavState, caldavBidirectionalEnabled: true,
    subscriptions: [{ ...caldavState.subscriptions[0], syncMode: 'bidirectional', outboundConflictCount: 1 }],
    conflicts: { subscriptionId: 'caldav-1', conflicts: [{ id: 'conflict-1', eventVersion: 2,
      localTitle: '<img src=x onerror=alert(1)>', remoteTitle: '<svg onload=alert(1)>',
      safeErrorCode: 'precondition_failed', canUseRemote: true }] },
  });
assert.match(writableCalendar, /option value="bidirectional">Two-way CalDAV/,
  'two-way mode appears only when its separate server switch is enabled');
assert.match(writableCalendar, /CalDAV · two-way sync/);
assert.match(writableCalendar, /data-calendar-conflict-list="caldav-1"/);
assert.match(writableCalendar, /data-calendar-conflict-keep="conflict-1"/);
assert.match(writableCalendar, /data-calendar-conflict-remote="conflict-1"/);
assert.doesNotMatch(writableCalendar, /<img src=x|<svg onload=/,
  'conflict summaries escape household titles before rendering');

const providerCalendar = calendarView({ today: '2027-01-02', unscheduled: [], calendars, events: [] },
  { anchor: '2027-01-02', view: 'agenda', member: '', category: '', calendarId: '' }, [], true, {
    enabled: true, googleEnabled: true, microsoftEnabled: true, subscriptions: [],
    providers: [{ id: 'provider-account', provider: 'google' }],
  });
assert.match(providerCalendar, /Google Calendar connected/,
  'adults can see which provider account is connected');
assert.match(providerCalendar, /data-calendar-provider-calendars="google"/,
  'adults can load calendars from the read-only provider account');
assert.match(providerCalendar, /data-calendar-provider-disconnect="provider-account"/,
  'adults can disconnect a provider account');
assert.match(providerCalendar, /data-calendar-provider-connect="microsoft"/,
  'unconnected providers can begin authorization');
assert.match(providerCalendar, /<option value="google">Google Calendar<\/option>/,
  'connected providers can be chosen when adding a read-only source');
assert.match(providerCalendar, /<option value="microsoft">Microsoft Outlook<\/option>/,
  'Microsoft calendars use the same read-only subscription flow');
assert.match(providerCalendar, /data-provider-calendar-list hidden/,
  'provider calendars are loaded only after an explicit action');
assert.doesNotMatch(providerCalendar, /access-token|refresh-token|client-secret/,
  'provider credentials never reach calendar markup');
const providerChildCalendar = calendarView({ today: '2027-01-02', unscheduled: [], calendars, events: [] },
  { anchor: '2027-01-02', view: 'agenda', member: '', category: '', calendarId: '' }, [], false, {
    enabled: true, googleEnabled: true, microsoftEnabled: true, subscriptions: [],
    providers: [{ id: 'provider-account', provider: 'google' }],
  });
assert.doesNotMatch(providerChildCalendar, /data-calendar-provider-|Google Calendar connected/,
  'child profiles do not see provider account management');

console.log('Calendar category UI checks passed.');
