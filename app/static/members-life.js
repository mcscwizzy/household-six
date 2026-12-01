import { escapeHtml as h } from './html.js';

const currency = new Intl.NumberFormat(undefined, { style: 'currency', currency: 'USD' });
const dollars = cents => currency.format(cents / 100);

export function habitsView(data) {
  return `<header class="greeting"><div><h1>Habits</h1><p class="subtle">${h(data?.date)}</p></div>
    <button class="primary" data-domain-open="habit">New habit</button></header>
    <div class="list">${data?.habits.length ? data.habits.map(habit => `<article class="card domain-row">
      <div class="actions"><strong class="item-title">${h(habit.title)}</strong><span class="badge">${habit.streak} ${habit.frequency === 'daily' ? 'day' : 'scheduled check-in'} streak</span></div>
      <p class="item-detail">${h([habit.display_name, habit.details,
        habit.frequency === 'daily' ? 'Every day' : habit.frequency === 'weekly'
          ? `Weekly · ${habit.weekdays.map(day => ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'][day]).join(', ')}`
          : `Every ${habit.intervalDays} days · from ${habit.startDate}`].filter(Boolean).join(' · '))}</p>
      ${habit.nextMilestone ? `<p class="item-detail">Next milestone: ${habit.nextMilestone} consecutive check-ins</p>` : ''}
      ${habit.achievements.length ? `<div class="habit-achievements" aria-label="Habit achievements">${habit.achievements.map(item => `<span class="badge">★ ${item.milestone} check-ins</span>`).join('')}</div>` : ''}
      <div class="actions">
        <button class="primary" data-habit-check="${h(habit.id)}" ${habit.checked || !habit.dueToday ? 'disabled' : ''}>${habit.checked ? 'Checked in today' : habit.dueToday ? 'Check in today' : 'Not scheduled today'}</button>
        <button class="text-button" data-habit-edit="${h(habit.id)}" aria-label="Edit habit ${h(habit.title)}">Edit</button>
      </div>
      ${habit.days.length ? `<details data-panel="habit-${h(habit.id)}"><summary>Recent check-ins</summary>
        <p class="item-detail">${h(habit.days.join(' · '))}</p></details>` : ''}
    </article>`).join('') : '<p class="empty">No habits to track yet.</p>'}</div>`;
}

export function habitForm(habit, members, adult, actor, today) {
  const chosen = new Set(habit?.weekdays || [0, 1, 2, 3, 4, 5, 6]);
  const weekdays = ['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'];
  const frequency = habit?.frequency || 'daily';
  const startDate = habit?.startDate || today || new Date().toISOString().slice(0, 10);
  return `<header class="greeting"><h1>${habit ? 'Edit habit' : 'New habit'}</h1></header>
    <form id="habit-form" class="card form form-card">
      <label class="field">Habit name<input name="title" maxlength="120" value="${h(habit?.title)}" required></label>
      <label class="field">Notes<textarea name="details" maxlength="1000">${h(habit?.details)}</textarea></label>
      <label class="field">Frequency<select name="frequency">
        <option value="daily" ${frequency === 'daily' ? 'selected' : ''}>Every day</option>
        <option value="weekly" ${frequency === 'weekly' ? 'selected' : ''}>Selected weekdays</option>
        <option value="interval" ${frequency === 'interval' ? 'selected' : ''}>Every N days</option>
      </select></label>
      <fieldset class="weekday-picks" ${frequency !== 'weekly' ? 'hidden disabled' : ''}>
        <legend>Check-in days</legend>${weekdays.map((day, index) => `<label><input type="checkbox" name="weekdays" value="${index}" ${chosen.has(index) ? 'checked' : ''}>${day}</label>`).join('')}
      </fieldset>
      <fieldset class="habit-interval-fields" ${frequency !== 'interval' ? 'hidden disabled' : ''}>
        <legend>Custom schedule</legend>
        <label class="field">Repeat every <input name="intervalDays" type="number" min="2" max="52" step="1" value="${h(habit?.intervalDays || 7)}" required> days</label>
        <label class="field">Start date<input name="startDate" type="date" value="${h(startDate)}" required></label>
      </fieldset>
      ${adult && !habit ? `<label class="field">Member<select name="memberId">${members.filter(member => member.role !== 'display').map(member =>
        `<option value="${h(member.id)}" ${member.id === actor ? 'selected' : ''}>${h(member.display_name)}</option>`).join('')}</select></label>` : ''}
      <div class="actions"><button class="primary">Save habit</button><button class="secondary" type="button" data-nav="habits">Cancel</button>
        ${habit ? '<button class="secondary danger" type="button" data-habit-archive>Archive</button>' : ''}</div>
    </form>`;
}

export function allowanceView(data, adult, today) {
  const schedules = data?.schedules || [];
  return `<header class="greeting"><h1>Allowance</h1></header>
    <div class="list">${data?.wallets.map(wallet => `<article class="card row dashboard-shopping">
      <strong>${h(wallet.display_name)}</strong><span>${dollars(wallet.balance)} available</span></article>`).join('') || ''}</div>
    ${adult && data?.wallets.length ? `<form class="card form form-card allowance-record" id="allowance-form">
      <h2>Record allowance</h2>
      <label class="field">Member<select name="memberId">${data.wallets.map(wallet => `<option value="${h(wallet.id)}">${h(wallet.display_name)}</option>`).join('')}</select></label>
      <label class="field">Type<select name="direction"><option value="credit">Credit</option><option value="paid">Payout</option></select></label>
      <label class="field">Amount in USD<input type="number" inputmode="decimal" name="amount" min="0.01" max="99999.99" step="0.01" required></label>
      <label class="field">Description<input name="note" maxlength="200" required></label>
      <button class="primary">Record entry</button>
    </form>` : ''}
    <div class="section-head"><h2>Scheduled credits</h2></div>
    <div class="list">${schedules.length ? schedules.map(schedule => `<article class="card row domain-row">
      <div class="item-main"><strong>${h(schedule.note)}</strong>
        <div class="item-detail">${h(schedule.displayName)} · ${dollars(schedule.amountCents)} · ${h(schedule.recurrence)}
          · next ${h(schedule.nextDue)}</div></div>
      ${adult ? `<button class="secondary" type="button" data-allowance-schedule-cancel="${h(schedule.id)}"
        data-version="${schedule.version}" aria-label="Cancel scheduled allowance for ${h(schedule.displayName)}">Cancel</button>` : ''}
    </article>`).join('') : '<p class="empty">No scheduled allowance credits.</p>'}</div>
    ${adult && data?.wallets.length ? `<form class="card form form-card" id="allowance-schedule-form">
      <h2>Schedule a credit</h2>
      <label class="field">Member<select name="memberId" required>${data.wallets.map(wallet =>
        `<option value="${h(wallet.id)}">${h(wallet.display_name)}</option>`).join('')}</select></label>
      <label class="field">Amount in USD<input type="number" inputmode="decimal" name="amount" min="0.01" max="99999.99" step="0.01" required></label>
      <label class="field">Description<input name="note" maxlength="200" required></label>
      <label class="field">Repeat<select name="recurrence"><option value="weekly">Weekly</option><option value="monthly">Monthly</option></select></label>
      <label class="field">First credit date<input name="startDate" type="date" min="${h(today)}" value="${h(today)}" required></label>
      <p class="item-detail">Scheduled credits post to the allowance ledger automatically. Disabled accounts skip credits while disabled.</p>
      <button class="primary">Save schedule</button>
    </form>` : ''}
    <div class="section-head"><h2>Recent entries</h2></div>
    <div class="list">${data?.entries.length ? data.entries.map(entry => `<article class="card row dashboard-shopping">
      <div><strong>${h(entry.note)}</strong><div class="item-detail">${h(entry.display_name)} · ${h(entry.created_at.slice(0, 10))}</div></div>
      <strong>${entry.amount_cents > 0 ? '+' : ''}${dollars(entry.amount_cents)}</strong>
    </article>`).join('') : '<p class="empty">No allowance entries.</p>'}</div>`;
}
