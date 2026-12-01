import { escapeHtml as h } from './html.js';

const categories = [
  ['calendar', 'Calendar'], ['chore', 'Chore'], ['routine', 'Routine'], ['habit', 'Habit'],
  ['meal', 'Meal'], ['inventory.expiration', 'Inventory expiration'],
  ['inventory.low_stock', 'Low stock'], ['maintenance', 'Home maintenance'],
  ['vehicle', 'Vehicle maintenance'], ['reward.approval', 'Reward approval'],
  ['announcement', 'Announcement'],
];
const categoryLabel = category => category === 'budget.obligation' ? 'Budget obligation'
  : (categories.find(([id]) => id === category) || ['', category])[1];

function dateTime(value) {
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? '' : new Intl.DateTimeFormat(undefined,
    { dateStyle: 'medium', timeStyle: 'short' }).format(date);
}

function timezoneOptions(selected) {
  const zones = [...new Set([selected, 'America/Chicago', 'America/New_York', 'America/Denver',
    'America/Los_Angeles', 'UTC'].filter(Boolean))];
  return zones.map(zone => `<option value="${h(zone)}" ${zone === selected ? 'selected' : ''}>${h(zone)}</option>`).join('');
}

export function notificationsView(data, role, members, memberId) {
  if (!data) return '<h1>Reminders & notifications</h1><p class="empty">Connect to load reminders.</p>';
  const adult = ['owner', 'admin', 'adult'].includes(role);
  const personal = role === 'child';
  const prefs = data.preferences || { enabled: true, quietStart: null, quietEnd: null, timezone: 'UTC' };
  const active = members.filter(member => !member.disabled_at && member.role !== 'display');
  const allowedMembers = personal ? active.filter(member => member.id === memberId) : active;
  const notifications = data.notifications?.length ? data.notifications.map(item => `<article class="card notification-row ${item.readAt ? 'read' : 'unread'}">
    <div class="item-main"><span class="badge">${h(categoryLabel(item.category))}</span>
      <strong>${h(item.title)}</strong>${item.body ? `<p class="item-detail">${h(item.body)}</p>` : ''}
      <span class="item-detail">Available ${h(dateTime(item.availableAt))}</span></div>
    ${item.readAt ? '<span class="badge">Read</span>' : `<button class="secondary" type="button" data-notification-read="${h(item.id)}">Mark read</button>`}
  </article>`).join('') : '<p class="empty">You have no notifications.</p>';
  const reminders = data.reminders?.length ? data.reminders.map(reminder => `<article class="card row notification-row">
    <div class="item-main"><strong>${h(reminder.title)}</strong><span class="badge">${h(categoryLabel(reminder.category))}</span>
      <span class="item-detail">${h(dateTime(reminder.dueAt))} · ${h(reminder.recurrence)}${reminder.interval > 1 ? ` every ${reminder.interval}` : ''}</span>
      <span class="item-detail">For ${h(reminder.memberIds.map(id => active.find(member => member.id === id)?.display_name || 'Household member').join(', '))}</span></div>
    ${adult || reminder.createdBy === memberId ? `<button class="secondary" type="button" data-reminder-cancel="${h(reminder.id)}" data-version="${reminder.version}">Cancel</button>` : ''}
  </article>`).join('') : '<p class="empty">No active reminders.</p>';
  return `<div class="greeting"><div><div class="eyebrow">Household schedule</div><h1>Reminders & notifications</h1><div class="subtle">${data.unreadCount ? `${data.unreadCount} unread` : 'No unread notifications'} · local in-app delivery</div></div></div>
    <section class="section-head"><h2>Inbox</h2></section><div class="list">${notifications}</div>
    <section class="section-head"><h2>Active reminders</h2></section><div class="list">${reminders}</div>
    ${adult || personal ? `<section class="card form"><h2>Create a reminder</h2><p class="item-detail">This reminder is saved on your household server and appears in members’ inboxes when due.</p>
      <form id="reminder-form" class="form"><label class="field">Title<input name="title" maxlength="120" required></label>
        <label class="field">Details<textarea name="body" maxlength="700"></textarea></label>
        <label class="field">Reminder type<select name="category">${categories.filter(([id]) => !personal || ['chore','routine','habit','meal'].includes(id)).map(([id,label]) => `<option value="${id}">${label}</option>`).join('')}</select></label>
        <label class="field">Date and time (device local time)<input name="dueAt" type="datetime-local" required></label>
        <label class="field">Repeat<select name="recurrence"><option value="once">Once</option><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option><option value="yearly">Yearly</option></select></label>
        <label class="field">Repeat every<input type="number" name="interval" min="1" max="52" value="1" required></label>
        ${adult ? `<fieldset class="recipient-options"><legend>Notify these household members</legend>${allowedMembers.map(member => `<label><input type="checkbox" name="memberIds" value="${h(member.id)}" checked> ${h(member.display_name)}</label>`).join('')}</fieldset>` : '<p class="item-detail">This reminder goes to your profile only.</p>'}
        <button class="primary">Save reminder</button></form></section>` : ''}
    <section class="card form"><h2>Notification preferences</h2><form id="notification-preferences-form" class="form">
      <label class="checkbox-field"><input type="checkbox" name="enabled" ${prefs.enabled ? 'checked' : ''}> Enable in-app notifications</label>
      <label class="field">Quiet hours begin<input name="quietStart" type="time" value="${h(prefs.quietStart || '')}"></label>
      <label class="field">Quiet hours end<input name="quietEnd" type="time" value="${h(prefs.quietEnd || '')}"></label>
      <label class="field">Timezone<select name="timezone">${timezoneOptions(prefs.timezone)}</select></label>
      <p class="item-detail">Reminders due during quiet hours appear after quiet hours end. External delivery is disabled.</p>
      <button class="secondary">Save notification preferences</button></form></section>`;
}
