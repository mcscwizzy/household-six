import { escapeHtml as h } from './html.js';
import { photoMediaPath } from './photos.js';

export function announcementsView(data, role, expired, members = []) {
  const adult = ['owner','admin','adult'].includes(role);
  return `<header class="greeting"><h1>Announcements</h1>
    ${adult ? '<button class="primary" data-domain-open="announcement">New announcement</button>' : ''}
  </header>
  ${adult ? `<button type="button" class="secondary" data-announcement-expired aria-pressed="${expired}">${expired ? 'Hide expired' : 'Show expired'}</button>` : ''}
  <div class="list announcement-list">${data?.items.length ? data.items.map(item => {
    const isExpired = item.expires_on && item.expires_on < data.date;
    return `<article class="card domain-row">
      <div class="actions"><h2>${h(item.title)}</h2>${item.pinned ? '<span class="badge">Pinned</span>' : ''}
        ${isExpired ? '<span class="badge">Expired</span>' : ''}</div>
      <p>${h(item.details)}</p>
      <p class="item-detail">${item.expires_on ? `Through ${h(item.expires_on)}` : ''}${adult ? ` · ${item.ackCount} acknowledged` : ''}</p>
      ${adult ? `<p class="item-detail">${item.targetedMemberIds?.length
        ? `For ${item.targetedMemberIds.map(id => members.find(member => member.id === id)?.display_name || 'Household member').map(h).join(', ')}`
        : 'For everyone in the household'}</p>` : ''}
      <div class="actions">
        ${role !== 'display' && !isExpired ? `<button class="secondary" data-announcement-ack="${h(item.id)}" ${item.acknowledged ? 'disabled' : ''}
          aria-label="Acknowledge ${h(item.title)}">${item.acknowledged ? 'Acknowledged' : 'Acknowledge'}</button>` : ''}
        ${adult ? `<button class="text-button" data-announcement-edit="${h(item.id)}">Edit</button>` : ''}
      </div>
    </article>`;
  }).join('') : '<p class="empty">No announcements.</p>'}</div>`;
}

export function announcementForm(item, members = []) {
  const selected = new Set(item?.targetedMemberIds || []);
  const eligible = members.filter(member => member.role !== 'display' && (!member.disabled_at || selected.has(member.id)));
  const listed = new Set(members.map(member => member.id));
  const unavailableTargets = [...selected].filter(id => !listed.has(id));
  return `<header class="greeting"><h1>${item ? 'Edit announcement' : 'New announcement'}</h1></header>
    <form class="card form form-card" id="announcement-form">
      <label class="field">Title<input name="title" maxlength="120" value="${h(item?.title)}" required></label>
      <label class="field">Message<textarea name="details" maxlength="1000" required>${h(item?.details)}</textarea></label>
      <label class="field">Keep visible through<input name="expiresOn" type="date" value="${h(item?.expires_on)}"></label>
      <label class="calendar-checkbox"><input name="pinned" type="checkbox" ${item?.pinned ? 'checked' : ''}> Pin to household display</label>
      <fieldset class="announcement-audience"><legend>Audience</legend>
        <p class="item-detail">Leave every member unchecked to show this to the whole household.</p>
        ${eligible.map(member => `<label><input type="checkbox" name="memberIds" value="${h(member.id)}" ${selected.has(member.id) ? 'checked' : ''}>
          ${h(member.display_name)} <span class="item-detail">${h(member.disabled_at ? `${member.role} · disabled` : member.role)}</span></label>`).join('')}
        ${unavailableTargets.map(id => `<input type="hidden" name="memberIds" value="${h(id)}">`).join('')}
        ${selected.size && (unavailableTargets.length || eligible.some(member => member.disabled_at && selected.has(member.id)))
          ? `<label><input type="checkbox" name="clearInactiveTargets" value="true"> Remove unavailable recipients. If none remain selected, this will become a household-wide announcement.</label>` : ''}
      </fieldset>
      <div class="actions"><button class="primary">Publish announcement</button>
        <button class="secondary" type="button" data-nav="announcements">Cancel</button>
        ${item ? '<button type="button" class="secondary danger" data-announcement-archive>Archive</button>' : ''}</div>
    </form>`;
}

function validWindow(start, end) {
  return start == null && end == null || typeof start === 'string' && typeof end === 'string'
    && /^([01][0-9]|2[0-3]):[0-5][0-9]$/.test(start)
    && /^([01][0-9]|2[0-3]):[0-5][0-9]$/.test(end) && start !== end;
}

function inWindow(value, start, end) {
  if (start == null && end == null) return true;
  if (!validWindow(start, end)) return false;
  const current = Number(value.replace(':', ''));
  const from = Number(start.replace(':', ''));
  const until = Number(end.replace(':', ''));
  return from < until ? current >= from && current < until : current >= from || current < until;
}

export function wallView(dashboard, data, household, timezone, now = new Date(), photoData = null) {
  const preferences = dashboard?.wallPreferences || {
    enabledWidgets: ['appointments', 'chores', 'meals', 'announcements'],
    showClock: true, showCalendar: true, screensaverEnabled: true,
  };
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: timezone, hour: '2-digit', minute: '2-digit',
    hourCycle: 'h23' }).formatToParts(now);
  const currentTime = `${parts.find(part => part.type === 'hour')?.value || '00'}:${parts.find(part => part.type === 'minute')?.value || '00'}`;
  const clock = new Intl.DateTimeFormat(undefined, { timeZone: timezone, hour: 'numeric', minute: '2-digit' }).format(now);
  const calendar = new Intl.DateTimeFormat(undefined, { timeZone: timezone, weekday: 'long', month: 'long', day: 'numeric' }).format(now);
  const displayOpen = inWindow(currentTime, preferences.displayStart, preferences.displayEnd);
  const quietConfigured = preferences.quietStart != null || preferences.quietEnd != null;
  const quiet = quietConfigured && (!validWindow(preferences.quietStart, preferences.quietEnd)
    || inWindow(currentTime, preferences.quietStart, preferences.quietEnd));
  const paused = !displayOpen || quiet;
  const overlay = `<div class="wall-overlays">${preferences.showClock ? `<span class="wall-clock">${h(clock)}</span>` : ''}
    ${preferences.showCalendar ? `<span class="wall-date">${h(calendar)}</span>` : ''}</div>`;
  if (paused) {
    if (!preferences.screensaverEnabled) return '<main class="wall wall-inactive" aria-label="Household display paused"></main>';
    return `<main class="wall wall-screensaver" aria-label="Household display screensaver">
      <header class="wall-head"><p class="eyebrow">${h(household)}</p>${overlay}</header></main>`;
  }
  const section = (heading, entries) => `<section class="card wall-card"><h2>${heading}</h2>
    ${entries.length ? `<ul>${entries.map(item => `<li><strong>${h(item.title)}</strong>
      ${item.details ? `<p>${h(item.details)}</p>` : ''}</li>`).join('')}</ul>` : '<p class="subtle">Nothing scheduled</p>'}</section>`;
  const widgets = new Set(preferences.enabledWidgets || []);
  const chores = [...(dashboard?.scheduledChores || []).filter(item => item.status === 'open'),
    ...(dashboard?.chores || []).filter(item => !item.completed)];
  const photos = photoData?.photos || [];
  const photoInterval = Math.max(5, Math.min(300, Number(photoData?.preferences?.intervalSeconds) || 10));
  const photoOrder = photoData?.preferences?.playbackOrder === 'random' ? 'random' : 'sequential';
  const photoWidget = widgets.has('photos') ? `<section class="card wall-photo-card"><h2>Family photos</h2>${photos.length
    ? `<div class="wall-photo-stage" data-photo-interval="${photoInterval}" data-photo-order="${photoOrder}">${photos.map((photo, index) => {
      const thumbnailUrl = h(photoMediaPath(photo.id, 'thumbnail'));
      const imageUrl = h(photoMediaPath(photo.id, 'image'));
      return `<figure data-photo-slide ${index ? 'hidden' : ''}>
      ${photo.mediaType === 'video' ? `<video src="${imageUrl}" poster="${thumbnailUrl}" aria-label="${h(photo.caption || `Video in ${photo.album}`)}" playsinline muted loop preload="none"></video>`
        : `<img src="${thumbnailUrl}" alt="${h(photo.caption || `Photo in ${photo.album}`)}">`}<figcaption>${h(photo.caption || photo.album)}</figcaption></figure>`;
    }).join('')}</div>`
    : '<p class="subtle">No photos are approved for the household display.</p>'}</section>` : '';
  return `<main class="wall"><header class="wall-head"><div><p class="eyebrow">${h(household)}</p>
    ${overlay}</div>
    <div class="actions"><button class="secondary" data-wall-fullscreen>Full screen</button>
    <button class="secondary" data-nav="today">Exit display</button></div></header>
    <div class="wall-grid">
      ${widgets.has('appointments') ? section('Appointments', dashboard?.appointments || []) : ''}
      ${widgets.has('chores') ? section('Chores', chores) : ''}
      ${widgets.has('meals') ? section('Meals', dashboard?.meals || []) : ''}
      ${widgets.has('announcements') ? section('Pinned announcements', data?.items.filter(item => item.pinned) || []) : ''}
      ${photoWidget}
    </div>
  </main>`;
}
