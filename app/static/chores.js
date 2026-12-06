import { formatDay } from './dates.js';
import { escapeHtml as h } from './html.js';

const ROUTINES = { morning: 'Morning routine', anytime: 'Anytime', bedtime: 'Bedtime routine' };
const STATUS = { pending: 'Waiting for approval', approved: 'Completed', declined: 'Try again' };
export function choreCard(item, canComplete, stepSaving = false) {
  const ready = ['open', 'declined'].includes(item.status);
  const checklist = item.checklist || [];
  const checklistDone = checklist.every(step => step.checked);
  const stepsEditable = ready && canComplete;
  return `<article class="card row item-card chore-card">
    ${ready && canComplete && checklistDone ? `<button class="check" data-chore-complete="${h(item.id)}" aria-label="Check off ${h(item.title)}"></button>` : ''}
    <div class="item-main"><div class="item-title">${h(item.title)}</div>
      <div class="item-detail">${h([item.memberName || 'Shared', item.details].filter(Boolean).join(' · '))}</div>
      ${checklist.length ? `<div class="chore-checklist" aria-label="Checklist for ${h(item.title)}">${checklist.map(step => `
        <button class="check chore-step-check ${step.checked ? 'done' : ''}" data-chore-step-occurrence="${h(item.id)}"
          data-chore-step-id="${h(step.id)}" aria-pressed="${step.checked ? 'true' : 'false'}"
          aria-label="${step.checked ? `Mark ${h(step.title)} incomplete` : `Complete ${h(step.title)}`}" ${stepsEditable && !stepSaving ? '' : 'disabled'}>${step.checked ? '✓' : ''}</button>
        <span class="${step.checked ? 'chore-step-done' : ''}">${h(step.title)}</span>`).join('')}</div>` : ''}
      ${ready && canComplete && checklist.length && !checklistDone ? '<span class="item-detail">Complete each step first</span>' : ''}
      ${item.status !== 'open' ? `<span class="badge">${STATUS[item.status]}</span>` : ''}
    </div>
    ${item.points ? `<strong class="badge">${item.points} pts</strong>` : ''}
  </article>`;
}

function choreHistorySearchView(state, members, role, today) {
  if (role === 'display') return '';
  const adult = ['owner', 'admin', 'adult'].includes(role);
  const filters = state?.filters || { dateFrom: '', dateTo: '', status: 'all', member: '' };
  const entries = state?.entries || [];
  return `<section class="card chore-history-search" aria-labelledby="chore-history-heading">
    <h2 id="chore-history-heading">Search completion history</h2>
    <p class="item-detail">Filter past chore completions. Older results load in small pages.</p>
    <form id="chore-history-search-form" class="form chore-history-filters">
      <label class="field">From<input type="date" name="dateFrom" max="${h(today)}" value="${h(filters.dateFrom)}"></label>
      <label class="field">Through<input type="date" name="dateTo" max="${h(today)}" value="${h(filters.dateTo)}"></label>
      <label class="field">Status<select name="status">${[['all','All statuses'],['pending','Waiting for approval'],['approved','Completed'],['declined','Try again']].map(([value,label]) =>
        `<option value="${value}" ${filters.status === value ? 'selected' : ''}>${label}</option>`).join('')}</select></label>
      ${adult ? `<label class="field">Household member<select name="member"><option value="">Everyone</option>${members.filter(member => member.role !== 'display').map(member =>
        `<option value="${h(member.id)}" ${filters.member === member.id ? 'selected' : ''}>${h(member.display_name)}</option>`).join('')}</select></label>` : ''}
      <button class="secondary" type="submit" ${state?.loading ? 'disabled' : ''}>${state?.loading ? 'Searching…' : 'Search history'}</button>
    </form>
    ${state ? entries.length ? `<div class="list" aria-live="polite">${entries.map(entry => `<div class="domain-row">
      <strong>${h(entry.title)}</strong><p class="item-detail">${h(entry.member_name)} · ${h(entry.due_date)} · ${STATUS[entry.status] || h(entry.status)}</p>
      ${adult && entry.status === 'pending' ? `<div class="actions"><button class="primary" data-chore-review="${h(entry.id)}" data-approve="true" aria-label="Approve chore ${h(entry.title)}">Approve</button>
      <button class="secondary" data-chore-review="${h(entry.id)}" data-approve="false">Decline</button></div>` : ''}
    </div>`).join('')}</div>` : '<p class="empty" aria-live="polite">No completions match these filters.</p>' : '<p class="empty">Choose filters and search to browse older completions.</p>'}
    ${state?.nextCursor ? `<button class="secondary" data-chore-history-more="${h(state.nextCursor)}" ${state.loading ? 'disabled' : ''}>Load older records</button>` : ''}
  </section>`;
}

export function choresView(data, day, today, role, legacy, renderTask, stepSaving = false, routineOrderEditing = false, domainSaving = false, options = {}) {
  const adult = ['owner', 'admin', 'adult'].includes(role);
  const order = data?.routineOrder?.length === Object.keys(ROUTINES).length ? data.routineOrder : Object.keys(ROUTINES);
  const times = data?.routineTimes || { morning: '08:00', anytime: '09:00', bedtime: '19:00' };
  const ordered = order.map(routine => [routine, ROUTINES[routine]]).filter(([, name]) => name);
  const sections = ordered.flatMap(([routine, name]) => {
    const entries = data?.scheduled.filter(item => item.routine === routine) || [];
    return entries.length ? [`<section><div class="section-head"><h2>${name}</h2></div>
      <div class="list">${entries.map(item => choreCard(item, role !== 'display' && day <= today, stepSaving)).join('')}</div></section>`] : [];
  });
  const history = data?.history || [];
  const historySearch = choreHistorySearchView(options.historySearch, options.members || [], role, today);
  const calendarLabel = formatDay(day, { weekday: 'long', month: 'long', day: 'numeric' });
  return `<header class="greeting"><div><h1>Chore board</h1><p class="subtle">${h(calendarLabel)}</p></div>
      ${adult ? `<div class="actions"><button class="secondary" data-chore-order-mode>${routineOrderEditing ? 'Done ordering' : 'Reorder routines'}</button><button class="primary" data-domain-open="chore">New chore</button></div>` : ''}</header>
    ${adult && routineOrderEditing ? `<section class="card chore-routine-order" aria-label="Routine settings"><h2>Routine settings</h2><p class="item-detail">Choose the board order and the local reminder time for each group.</p><ol>${ordered.map(([routine, name], index) => `<li><strong>${h(name)}</strong><div class="actions"><button class="secondary" data-chore-routine-move="${h(routine)}" data-direction="up" aria-label="Move ${h(name)} earlier" ${index === 0 || domainSaving ? 'disabled' : ''}>↑ Earlier</button><button class="secondary" data-chore-routine-move="${h(routine)}" data-direction="down" aria-label="Move ${h(name)} later" ${index === ordered.length - 1 || domainSaving ? 'disabled' : ''}>↓ Later</button></div></li>`).join('')}</ol><form class="form chore-routine-times" data-chore-routine-times><label class="field">Morning routine reminder time<input type="time" name="morning" value="${h(times.morning)}" required></label><label class="field">Anytime chore reminder time<input type="time" name="anytime" value="${h(times.anytime)}" required></label><label class="field">Bedtime routine reminder time<input type="time" name="bedtime" value="${h(times.bedtime)}" required></label><button class="primary" type="submit" ${domainSaving ? 'disabled' : ''}>Save routine reminder times</button></form></section>` : ''}
    <div class="actions">
      <button class="secondary" data-chore-step="-1" aria-label="Previous chore day">‹</button>
      <button class="secondary" data-chore-step="0">Today</button>
      <button class="secondary" data-chore-step="1" aria-label="Next chore day">›</button>
      <label class="field">Chore date<input id="chore-date" type="date" value="${h(day)}"></label>
    </div>
    ${sections.join('') || '<p class="empty">No scheduled chores on this day.</p>'}
    ${legacy.length ? `<div class="section-head"><h2>To-dos</h2></div><div class="list">${legacy.map(renderTask).join('')}</div>` : ''}
    ${adult && data?.templates?.length ? `<details class="card domain-details"><summary>Manage chore schedules</summary>
      <div class="list">${data.templates.map(template => `<div class="row domain-row">
        <div><strong>${h(template.title)}</strong><div class="item-detail">${h(template.repeat)} · ${h(template.start_date)}</div></div>
        <button class="text-button" data-chore-edit="${h(template.id)}" aria-label="Edit chore ${h(template.title)}">Edit</button>
      </div>`).join('')}</div></details>` : ''}
    ${historySearch}
    ${history.length ? `<details class="card domain-details" ${adult && history.some(entry => entry.status === 'pending') ? 'open' : ''}>
      <summary>Completion history</summary>
      <div class="list">${history.map(entry => `<div class="domain-row">
        <strong>${h(entry.title)}</strong>
        <p class="item-detail">${h(entry.member_name)} · ${h(entry.due_date)} · ${STATUS[entry.status]}</p>
        ${adult && entry.status === 'pending' ? `<div class="actions">
          <button class="primary" data-chore-review="${h(entry.id)}" data-approve="true" aria-label="Approve chore ${h(entry.title)}">Approve</button>
          <button class="secondary" data-chore-review="${h(entry.id)}" data-approve="false">Decline</button>
        </div>` : ''}
      </div>`).join('')}</div>
    </details>` : ''}`;
}

export function choreForm(template, members, today) {
  const assignments = template?.assignees.map(assignee => assignee.member_id) || [];
  return `<header class="greeting"><h1>${template ? 'Edit chore' : 'New chore'}</h1></header>
    <form id="chore-form" class="card form form-card">
      <label class="field">Chore name<input name="title" maxlength="120" value="${h(template?.title)}" required></label>
      <label class="field">Instructions<textarea name="details" maxlength="1000">${h(template?.details)}</textarea></label>
      <label class="field">Checklist<textarea name="checklist" maxlength="3200" aria-describedby="chore-checklist-help">${h((template?.checklist || []).map(step => step.title).join('\n'))}</textarea></label>
      <p class="item-detail" id="chore-checklist-help">One step per line, up to 20 steps. Checklist edits apply to occurrences that have not started.</p>
      <label class="field">First day<input type="date" name="start" value="${h(template?.start_date || today)}" required></label>
      <label class="field">Repeat<select name="repeat">
        ${[['once','Once'],['daily','Every day'],['weekly','Every week']].map(([id,label]) =>
          `<option value="${id}" ${template?.repeat === id ? 'selected' : ''}>${label}</option>`).join('')}
      </select></label>
      <label class="field">Routine<select name="routine">
        ${Object.entries(ROUTINES).map(([id,label]) => `<option value="${id}" ${(template?.routine || 'anytime') === id ? 'selected' : ''}>${label}</option>`).join('')}
      </select></label>
      <fieldset class="domain-fieldset"><legend>Assign to</legend>
        <p class="item-detail">Leave empty for one shared chore. Choose multiple members to give each person a chore.</p>
        ${members.filter(member => member.role !== 'display').map(member =>
          `<label class="calendar-checkbox"><input type="checkbox" name="assignees" value="${h(member.id)}"
            ${assignments.includes(member.id) ? 'checked' : ''}> ${h(member.display_name)}</label>`).join('')}
      </fieldset>
      <label class="field">Points<input type="number" name="points" min="0" max="10000" value="${template?.points || 0}" required></label>
      <label class="calendar-checkbox"><input type="checkbox" name="approvalRequired" ${template?.requires_approval ? 'checked' : ''}> Require adult approval</label>
      <div class="actions">
        <button class="primary">Save chore</button>
        <button class="secondary" data-nav="tasks" type="button">Cancel</button>
        ${template ? '<button class="secondary danger" data-chore-archive type="button">Archive schedule</button>' : ''}
      </div>
    </form>`;
}
