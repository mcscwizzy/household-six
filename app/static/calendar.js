import { escapeHtml as h } from './html.js';
import { formatClock, formatDay, shiftDay, shiftMonth, weekday } from './dates.js';

export const CALENDAR_VIEWS = ['month', 'week', 'day', 'agenda'];
export const CALENDAR_CATEGORIES = [
  ['general', 'General'], ['family', 'Family'], ['school', 'School'], ['appointment', 'Appointment'],
  ['birthday', 'Birthday'], ['anniversary', 'Anniversary'], ['maintenance', 'Maintenance'], ['other', 'Other'],
];
export const COLOR_NAMES = {
  '#233C32': 'forest', '#78937D': 'sage', '#C69A5D': 'gold',
  '#54768C': 'blue', '#9B6B72': 'rose', '#7B6C9B': 'violet',
};

export function rangeFor({ anchor, view }) {
  if (view === 'month') {
    const first = shiftMonth(anchor, 0);
    const start = shiftDay(first, -weekday(first));
    return { start, end: shiftDay(start, 42) };
  }
  if (view === 'week') {
    const start = shiftDay(anchor, -weekday(anchor));
    return { start, end: shiftDay(start, 7) };
  }
  return { start: anchor, end: shiftDay(anchor, view === 'agenda' ? 30 : 1) };
}

export function moveCalendar({ anchor, view }, direction) {
  if (view === 'month') return shiftMonth(anchor, direction);
  return shiftDay(anchor, direction * (view === 'week' ? 7 : view === 'agenda' ? 30 : 1));
}

function eventDates(event) {
  const start = event.occurrenceStart;
  const end = event.occurrenceEnd;
  const exclusive = event.allDay || end.slice(11, 19) === '00:00:00';
  return [start.slice(0, 10), exclusive ? shiftDay(end.slice(0, 10), -1) : end.slice(0, 10)];
}

export function calendarEvent(event, canEdit, compact = false, day = event.occurrenceStart?.slice(0, 10)) {
  const firstDay = event.occurrenceStart?.slice(0, 10);
  const clock = event.allDay ? 'All day'
    : firstDay === day ? formatClock(event.occurrenceStart) : 'Continues';
  const end = event.occurrenceEnd?.slice(0, 10) === day ? formatClock(event.occurrenceEnd) : '';
  const color = COLOR_NAMES[event.memberColor] || 'sage';
  const category = CALENDAR_CATEGORIES.find(([value]) => value === (event.category || 'general'))?.[1] || 'Other';
  const badge = event.category && event.category !== 'general'
    ? `<span class="calendar-event-category" aria-hidden="true">${h(category)}</span>` : '';
  const readOnly = event.readOnly
    ? '<span class="calendar-event-readonly">Read-only</span>' : '';
  const calendar = !compact && event.calendarName
    ? `<span class="calendar-event-calendar" style="--calendar-color:${h(event.calendarColor || '#78937D')}">${h(event.calendarName)}</span>` : '';
  const text = `${readOnly}${badge}${calendar}<span class="calendar-event-title">${h(event.title)}</span>
    ${compact ? '' : `<span class="item-detail">${h([clock, end && !event.allDay ? `to ${end}` : '', event.memberName].filter(Boolean).join(' '))}</span>
    ${event.details ? `<span class="item-detail">${h(event.details)}</span>` : ''}`}`;
  const style = `calendar-event calendar-color-${color}${compact ? ' calendar-event-compact' : ''}`;
  return canEdit && !event.readOnly
    ? `<button type="button" class="${style}" data-calendar-edit="${h(event.id)}" data-calendar-occurrence="${h(event.occurrenceDate || firstDay)}">${text}</button>`
    : `<div class="${style}">${text}</div>`;
}

const SUBSCRIPTION_ERRORS = {
  invalid_url: 'Feed address is invalid', unsafe_destination: 'Public destination rejected',
  dns_error: 'Feed host could not be resolved', network_error: 'Could not reach feed',
  redirect: 'Redirects are not followed', invalid_status: 'Feed returned an unsupported response',
  too_large: 'Feed exceeds 512 KiB', invalid_response: 'Feed response could not be read',
  parse_error: 'Feed data could not be read',
};

function subscriptionTimestamp(value) {
  if (!value) return 'Not scheduled';
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? 'Unavailable' : date.toLocaleString();
}

function subscriptionPanel(state, canManage) {
  if (!canManage || !state?.enabled) return '';
  const feeds = state.subscriptions || [];
  const providerRows = [
    ['google', 'Google Calendar', state.googleEnabled],
    ['microsoft', 'Microsoft Outlook', state.microsoftEnabled],
  ].filter(([, , enabled]) => enabled).map(([provider, label]) => {
    const account = (state.providers || []).find(item => item.provider === provider);
    if (!account) return '<article class="calendar-provider-item"><strong>' + h(label) + '</strong>' +
      '<span class="item-detail">Optional read-only sync</span>' +
      '<button class="secondary" type="button" data-calendar-provider-connect="' + h(provider) +
      '"' + (state.providerBusy ? ' disabled' : '') + '>Connect ' + h(label) + '</button></article>';
    return '<article class="calendar-provider-item"><strong>' + h(label) + ' connected</strong>' +
      '<span class="item-detail">Read-only access · tokens are encrypted on this server</span>' +
      '<div class="actions"><button class="secondary" type="button" data-calendar-provider-calendars="' +
      h(provider) + '"' + (state.providerBusy ? ' disabled' : '') + '>Load calendars</button>' +
      '<button class="secondary danger" type="button" data-calendar-provider-disconnect="' +
      h(account.id) + '"' + (state.providerBusy ? ' disabled' : '') + '>Disconnect</button></div></article>';
  }).join('');
  const providerOptions = [
    ['google', 'Google Calendar', state.googleEnabled],
    ['microsoft', 'Microsoft Outlook', state.microsoftEnabled],
  ].filter(([, , enabled]) => enabled)
    .map(([value, label]) => '<option value="' + h(value) + '">' + h(label) + '</option>').join('');
  const cards = feeds.map(feed => {
    const status = feed.status === 'synced' ? 'Up to date' : feed.status === 'pending'
      ? 'Waiting for first sync' : 'Needs attention';
    const safeError = SUBSCRIPTION_ERRORS[feed.safeErrorCode] || '';
    const outboundStatus = feed.syncMode === 'bidirectional'
      ? [feed.outboundPendingCount ? `${feed.outboundPendingCount} change${feed.outboundPendingCount === 1 ? '' : 's'} waiting` : '',
        feed.outboundConflictCount ? `${feed.outboundConflictCount} conflict${feed.outboundConflictCount === 1 ? '' : 's'} need review` : '']
        .filter(Boolean).join(' · ') : '';
    const busy = !!state.busyId;
    const sourceEnabled = feed.sourceType === 'caldav' ? state.caldavEnabled
      : feed.sourceType === 'google' ? state.googleEnabled
        : feed.sourceType === 'microsoft' ? state.microsoftEnabled : state.icsEnabled !== false;
    const sourceLabel = feed.sourceType === 'caldav' ? (feed.syncMode === 'bidirectional'
      ? 'CalDAV · two-way sync' : 'CalDAV · read-only')
      : feed.sourceType === 'google' ? 'Google Calendar · read-only'
        : feed.sourceType === 'microsoft' ? 'Microsoft Outlook · read-only' : 'Public iCalendar · read-only';
    const openedConflicts = state.conflicts?.subscriptionId === feed.id;
    const conflicts = openedConflicts ? state.conflicts.conflicts || [] : [];
    const conflictRows = conflicts.length ? conflicts.map(conflict => {
      const reason = conflict.safeErrorCode === 'remote_missing' ? 'The remote event was removed.'
        : conflict.safeErrorCode === 'precondition_failed' ? 'Both calendars changed this event.'
          : 'The event needs review before synchronization.';
      const remote = conflict.remoteTitle ? `<p class="item-detail">Remote version: <strong>${h(conflict.remoteTitle)}</strong></p>`
        : conflict.safeErrorCode === 'remote_missing' ? '<p class="item-detail">The remote version is missing.</p>' : '';
      const actions = `<button class="secondary" type="button" data-calendar-conflict-keep="${h(conflict.id)}" ${state.conflictsBusy ? 'disabled' : ''}>Keep local</button>` +
        (conflict.canUseRemote ? `<button class="secondary danger" type="button" data-calendar-conflict-remote="${h(conflict.id)}" ${state.conflictsBusy ? 'disabled' : ''}>Use remote</button>` : '');
      return `<article class="calendar-conflict-item"><div><strong>${h(conflict.localTitle || 'Calendar event')}</strong><p class="item-detail">${h(reason)}</p>${remote}</div><div class="actions">${actions}</div></article>`;
    }).join('') : '<p class="empty">No unresolved calendar conflicts.</p>';
    return `<article class="calendar-subscription-item">
      <div><strong>${h(feed.name)}</strong><span class="calendar-event-calendar" style="--calendar-color:#78937D">${h(feed.calendarName)}</span>
        <span class="calendar-subscription-source">${h(sourceLabel)}</span></div>
      <p class="calendar-subscription-status" role="status">${h(status)}${outboundStatus ? ` · ${h(outboundStatus)}` : ''}${safeError ? ` · ${h(safeError)}` : ''}</p>
      <dl><div><dt>Last sync</dt><dd>${h(subscriptionTimestamp(feed.lastSyncAt))}</dd></div>
        <div><dt>Next sync</dt><dd>${h(subscriptionTimestamp(feed.nextSyncAt))}</dd></div></dl>
      ${sourceEnabled ? '' : '<p class="item-detail">This provider is disabled in server configuration.</p>'}
      <div class="actions"><button class="secondary" type="button" data-calendar-subscription-sync="${h(feed.id)}" ${busy || !sourceEnabled ? 'disabled' : ''}>Sync now</button>
        ${feed.sourceType === 'caldav' && feed.syncMode === 'bidirectional' ? `<button class="secondary" type="button" data-calendar-conflict-list="${h(feed.id)}" ${state.conflictsBusy ? 'disabled' : ''}>${openedConflicts ? 'Hide conflicts' : 'Review conflicts'}</button>` : ''}
        <button class="secondary danger" type="button" data-calendar-subscription-delete="${h(feed.id)}" ${busy ? 'disabled' : ''}>Remove source</button></div>
      ${openedConflicts ? `<div class="calendar-conflict-list" aria-live="polite">${conflictRows}</div>` : ''}
    </article>`;
  }).join('');
  return `<section class="card calendar-subscriptions" aria-labelledby="calendar-subscriptions-heading">
    <h2 id="calendar-subscriptions-heading">Calendar subscriptions</h2>
    <p class="item-detail">Read-only sources import events from their provider. An optional CalDAV two-way source can send local event changes after explicit opt-in. Source addresses and credentials stay private.</p>
    ${providerRows}
    <form id="calendar-subscription-form" class="form">
      <label class="field">Feed name<input name="name" maxlength="80" autocomplete="off" required></label>
      <label class="field">Source type<select name="sourceType" required>
        <option value="ics">Public iCalendar feed</option>
        ${providerOptions}
        ${state.caldavEnabled ? '<option value="caldav">CalDAV account</option>' : ''}
      </select></label>
      <label class="field" data-subscription-url>Public feed or CalDAV server URL<input type="url" name="url" maxlength="2048" autocomplete="off" placeholder="https://calendar.example/calendar/" required></label>
      ${state.caldavEnabled ? `<fieldset data-caldav-credentials hidden><legend>CalDAV credentials</legend>
        <label class="field">Account name<input name="username" maxlength="320" autocomplete="username"></label>
        <label class="field">App-specific password<input type="password" name="appPassword" maxlength="512" autocomplete="new-password"></label>
        ${state.caldavBidirectionalEnabled ? `<label class="field">Synchronization<select name="syncMode"><option value="read_only">Read-only import</option><option value="bidirectional">Two-way CalDAV</option></select></label>
          <p class="item-detail">Two-way mode sends calendar event changes to this CalDAV collection. Changes use conditional ETags; conflicts stop automatic writes until an adult chooses which version to keep.</p>` : '<input type="hidden" name="syncMode" value="read_only">'}
        <p class="item-detail">For iCloud, use your Apple Account email and an app-specific password. Apple requires two-factor authentication to create one. Enter the CalDAV HTTPS address for your account, then use Find calendars. Read-only mode imports events. Two-way mode is conditional and has not been verified with a live Apple account. <a href="https://support.apple.com/en-us/102654" target="_blank" rel="noopener noreferrer">Create an app-specific password</a>. Credentials are encrypted on this server.</p>
      </fieldset>
      <button class="secondary" type="button" data-caldav-discover hidden>Find calendars on this server</button>
      <div data-caldav-discovery hidden aria-live="polite">
        <label class="field">Discovered event calendar<select data-caldav-select></select></label>
        <p class="item-detail" data-caldav-discovery-status></p>
      </div>` : ''}
      <fieldset data-provider-calendar-list hidden><legend>Provider calendar</legend>
        <label class="field">Choose a connected calendar<select name="externalCalendarId" data-provider-calendar-select>
          <option value="">Load and choose a provider calendar</option>
        </select></label>
        <p class="item-detail" data-provider-calendar-status aria-live="polite"></p>
      </fieldset>
      <label class="field">Add events to<select name="calendarId" required>
        ${(state.calendars || []).map(calendar => `<option value="${h(calendar.id)}">${h(calendar.name)}</option>`).join('')}
      </select></label>
      <button class="secondary" ${state.saving || state.busyId ? 'disabled' : ''}>Add calendar source</button>
    </form>
    ${cards ? `<div class="calendar-subscription-list">${cards}</div>` : '<p class="empty">No subscribed feeds yet.</p>'}
  </section>`;
}

function byDay(events, day) {
  return events.filter(event => {
    const [first, last] = eventDates(event);
    return day >= first && day <= last;
  });
}

export function calendarView(data, state, members, canEdit, subscriptionState = null) {
  const { anchor, view, member, category, calendarId } = state;
  const { start, end } = rangeFor(state);
  const today = data?.today;
  const events = (data?.events || []).filter(event => !category || (event.category || 'general') === category);
  const unscheduled = (data?.unscheduled || []).filter(event => !category || (event.category || 'general') === category);
  let heading = formatDay(anchor, { month: 'long', year: 'numeric' });
  if (view === 'day') heading = formatDay(anchor, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' });
  if (view === 'week' || view === 'agenda') heading = `${formatDay(start, { month: 'short', day: 'numeric' })} – ${formatDay(shiftDay(end, -1), { month: 'short', day: 'numeric', year: 'numeric' })}`;

  const days = [];
  for (let day = start; day < end; day = shiftDay(day, 1)) {
    const entries = byDay(events, day);
    if (view === 'agenda' && entries.length === 0) continue;
    if (view === 'month') {
      const label = formatDay(day, { month: 'long', day: 'numeric' });
      days.push(`<div class="calendar-cell ${day.slice(0, 7) !== anchor.slice(0, 7) ? 'calendar-outside' : ''}">
        <button class="calendar-date ${day === today ? 'calendar-current' : ''}" data-calendar-day="${day}"
          aria-label="${h(label)}${entries.length ? `, ${entries.length} events` : ''}">${Number(day.slice(-2))}</button>
        ${entries.slice(0, 3).map(event => calendarEvent(event, canEdit, true, day)).join('')}
        ${entries.length > 3 ? `<button class="calendar-more" data-calendar-day="${day}">+${entries.length - 3}</button>` : ''}
      </div>`);
    } else {
      const label = formatDay(day, { weekday: 'long', month: 'short', day: 'numeric' });
      days.push(`<section class="calendar-day-group">
        ${view !== 'day' ? `<h3><button class="text-button" data-calendar-day="${day}">${h(label)}</button></h3>` : ''}
        ${entries.length ? entries.map(event => calendarEvent(event, canEdit, false, day)).join('') : '<p class="subtle">No events</p>'}
      </section>`);
    }
  }
  const options = members.filter(entry => entry.role !== 'display').map(entry =>
    `<option value="${h(entry.id)}" ${entry.id === member ? 'selected' : ''}>${h(entry.display_name)}</option>`).join('');
  const categoryOptions = CALENDAR_CATEGORIES.map(([value, label]) =>
    `<option value="${value}" ${value === category ? 'selected' : ''}>${label}</option>`).join('');
  const calendarOptions = (data?.calendars || []).map(entry =>
    `<option value="${h(entry.id)}" ${entry.id === calendarId ? 'selected' : ''}>${h(entry.name)}</option>`).join('');
  return `<header class="greeting"><div><h1>Calendar</h1><p class="subtle">${h(data?.timezone || '')}</p></div>
    ${canEdit ? '<button class="primary" data-calendar-new>New event</button>' : ''}
  </header>
  <div class="calendar-controls">
    <div class="calendar-views" aria-label="Calendar view">${CALENDAR_VIEWS.map(value =>
      `<button class="chip ${value === view ? 'active' : ''}" aria-pressed="${value === view}" data-calendar-view="${value}">${value}</button>`).join('')}</div>
    <label class="field">Show member<select id="calendar-member"><option value="">Everyone</option>${options}</select></label>
    <label class="field">Show category<select id="calendar-category"><option value="">All categories</option>${categoryOptions}</select></label>
    <label class="field">Show calendar<select id="calendar-collection"><option value="">All calendars</option>${calendarOptions}</select></label>
  </div>
  <div class="calendar-controls calendar-navigation">
    <h2>${h(heading)}</h2>
    <div class="actions">
      <button class="secondary" data-calendar-step="-1" aria-label="Previous ${view}">‹</button>
      <button class="secondary" data-calendar-today>Today</button>
      <button class="secondary" data-calendar-step="1" aria-label="Next ${view}">›</button>
    </div>
  </div>
  ${!data ? '<p class="subtle">Connect to load the calendar.</p>' : ''}
  ${view === 'month' ? `<div class="calendar-month" aria-label="Month grid">
    ${['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].map(name => `<span class="calendar-weekday">${name}</span>`).join('')}
    ${days.join('')}
  </div>` : `<div class="calendar-${view}">${days.join('') || '<p class="empty">No events in this date range.</p>'}</div>`}
  ${view === 'agenda' && unscheduled.length ? `<section class="calendar-day-group">
    <h3>Unscheduled</h3>${unscheduled.map(event => calendarEvent(event, canEdit)).join('')}</section>` : ''}
  <div class="calendar-controls calendar-exchange">
    <a href="/api/calendar/export" download>Export iCalendar</a>
    ${canEdit ? `<form id="calendar-import" class="actions">
      <label class="field">iCalendar file<input type="file" name="ics" accept=".ics,text/calendar" required></label>
      <button class="secondary">Import</button>
    </form>` : ''}
  </div>
  ${canEdit ? `<details class="card calendar-create"><summary>Add calendar</summary><form id="calendar-collection-form" class="form">
    <label class="field">Calendar name<input name="name" maxlength="80" required></label>
    <label class="field">Color<select name="color">
      <option value="#78937D">Sage</option><option value="#233C32">Forest</option><option value="#C69A5D">Gold</option>
      <option value="#54768C">Blue</option><option value="#9B6B72">Rose</option><option value="#7B6C9B">Violet</option>
    </select></label><button class="secondary">Create calendar</button>
  </form></details>` : ''}
  ${subscriptionPanel({ ...subscriptionState, calendars: data?.calendars || [] }, canEdit)}`;
}

export function calendarForm(event, memberList, day, skippedDay, allDay, calendarList = [], selectedCalendar = '') {
  const input = allDay ? 'date' : 'datetime-local';
  const defaultStart = allDay ? day : `${day}T09:00`;
  const defaultEnd = allDay ? shiftDay(day, 1) : `${day}T10:00`;
  const startValue = event?.draftStart ?? (event?.scope === 'series'
    ? event.seriesStart || event.start : event?.occurrenceLocalStart || event?.start);
  const endValue = event?.draftEnd ?? (event?.scope === 'series'
    ? event.seriesEnd || event.end : event?.occurrenceLocalEnd || event?.end);
  const format = (value, fallback) => {
    if (!value) return fallback;
    if (allDay) return value.slice(0, 10);
    return value.length > 10 ? value.slice(0, 16) : `${value}T09:00`;
  };
  const repeat = event?.rule?.startsWith('FREQ=') && !event.rule.includes(';')
    ? event.rule.slice(5).toLowerCase() : event?.rule ? 'imported' : '';
  const hasOccurrenceScope = !!(event?.rule && skippedDay);
  const occurrenceScope = hasOccurrenceScope ? `<label class="field">Apply changes to<select name="scope">
      <option value="occurrence" ${event?.scope !== 'series' && event?.scope !== 'future' ? 'selected' : ''}>This occurrence only</option>
      <option value="future" ${event?.scope === 'future' ? 'selected' : ''}>This and future occurrences</option>
      <option value="series" ${event?.scope === 'series' ? 'selected' : ''}>Entire repeating series</option>
    </select></label><p class="subtle">Choose whether the change affects this date, this date and later dates, or the full series.</p>` : '';
  const recurrenceDisabled = hasOccurrenceScope && event?.scope !== 'series' && event?.scope !== 'future' ? 'disabled' : '';
  const choices = [['', 'No repeat'], ['daily', 'Daily'], ['weekly', 'Weekly'], ['monthly', 'Monthly'], ['yearly', 'Yearly']];
  if (repeat === 'imported') choices.push(['imported', 'Imported recurrence rule']);
  return `<header class="greeting"><h1>${event?.id ? 'Edit calendar event' : 'New calendar event'}</h1></header>
  <form id="calendar-event-form" class="card form form-card">
    ${event?.timezone ? `<p class="subtle">Event timezone · ${h(event.timezone)}</p>` : ''}
    <label class="field">Event title<input name="title" maxlength="120" value="${h(event?.title)}" required></label>
    <label class="field">Notes<textarea name="details" maxlength="1000">${h(event?.details)}</textarea></label>
    <label class="field">Category<select name="category">
      ${CALENDAR_CATEGORIES.map(([value, label]) => `<option value="${value}" ${value === (event?.category || 'general') ? 'selected' : ''}>${label}</option>`).join('')}</select></label>
    <label class="field">Calendar<select name="calendarId">
      ${calendarList.map(entry => `<option value="${h(entry.id)}" ${entry.id === (event?.calendarId || selectedCalendar || calendarList.find(item => item.isDefault)?.id) ? 'selected' : ''}>${h(entry.name)}</option>`).join('')}</select></label>
    <label class="calendar-checkbox"><input type="checkbox" name="allDay" ${allDay ? 'checked' : ''}> All-day event</label>
    <label class="field">Start<input type="${input}" name="start" value="${h(format(startValue, defaultStart))}" required></label>
    <label class="field">${allDay ? 'End date (exclusive)' : 'End'}<input type="${input}" name="end" value="${h(format(endValue, defaultEnd))}" required></label>
    <label class="field">Member<select name="assignedTo"><option value="">Whole household</option>
      ${memberList.filter(member => member.role !== 'display').map(member =>
        `<option value="${h(member.id)}" ${member.id === event?.assignedTo ? 'selected' : ''}>${h(member.display_name)}</option>`).join('')}</select></label>
    ${occurrenceScope}
    <label class="field">Repeat<select name="repeat" ${recurrenceDisabled}>
      ${choices.map(([value, label]) => `<option value="${value}" ${repeat === value ? 'selected' : ''}>${label}</option>`).join('')}</select></label>
    <label class="field">Skip dates (YYYY-MM-DD, separated by commas)
      <input name="exceptions" ${recurrenceDisabled} value="${h(event?.exceptions?.join(', '))}" placeholder="2026-12-25"></label>
    <div class="actions">
      <button class="primary">Save event</button>
      <button class="secondary" type="button" data-calendar-cancel>Cancel</button>
      ${event?.id ? '<button class="secondary danger" type="button" data-calendar-delete>Delete event</button>' : ''}
      ${event?.id && event.rule && skippedDay ? `<button class="secondary" type="button" data-calendar-skip="${h(skippedDay)}">Skip this occurrence</button>` : ''}
    </div>
  </form>`;
}
