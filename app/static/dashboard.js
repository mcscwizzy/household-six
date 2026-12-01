import { calendarEvent } from './calendar.js';
import { formatDay } from './dates.js';
import { escapeHtml as h } from './html.js';

export const TODAY_SECTION_OPTIONS = [
  ['appointments', "Today's appointments"], ['upcoming', 'Upcoming events'], ['meals', 'Planned meals'],
  ['chores', "Today's chores"], ['overdue', 'Overdue chores'], ['unscheduled', 'Chores without a due date'],
  ['maintenance', 'Home maintenance due'], ['vehicles', 'Vehicle reminders'],
  ['shopping', 'Shopping summary'], ['rewards', 'Reward balances'],
];
export const TODAY_SECTIONS = TODAY_SECTION_OPTIONS.map(([id]) => id);

export function dashboardView(data, household, canAdd, renderTask, renderBalances) {
  const date = data ? formatDay(data.date, { weekday: 'long', month: 'long', day: 'numeric' }) : '';
  const header = `<header class="greeting"><div><p class="eyebrow">${h(household)}${date ? ` · ${h(date)}` : ''}</p>
    <h1>Today</h1></div>${canAdd ? '<button class="secondary" data-action="add">＋ Add</button>' : ''}</header>`;
  if (!data) return `${header}<p class="empty">Connect to load your household’s schedule.</p>`;
  const visible = new Set(data.preferences?.visibleSections || TODAY_SECTIONS);
  const section = (key, label, nav, rows, render, empty) => !visible.has(key) ? '' : `<section>
    <div class="section-head"><h2>${label}</h2>
    <button class="text-button" data-nav="${nav}">${({ calendar: 'Calendar', tasks: 'Chores', meals: 'Meal plan', shopping: 'Lists', rewards: 'Rewards', maintenance: 'Maintenance', vehicles: 'Vehicles' })[nav]} →</button></div>
    ${rows.length ? `<div class="list">${rows.map(render).join('')}</div>` : `<p class="empty">${empty}</p>`}
  </section>`;
  const renderUpcoming = event => {
    const day = event.occurrenceStart.slice(0, 10);
    return `<div><div class="subtle">${formatDay(day, { weekday: 'short', month: 'short', day: 'numeric' })}</div>
      ${calendarEvent(event, false)}</div>`;
  };
  return `${header}<div class="dashboard-columns">
    <div>
      ${section('appointments', 'Today’s appointments', 'calendar', data.appointments, event => calendarEvent(event, false, false, data.date), 'No appointments today.')}
      ${section('upcoming', 'Upcoming events', 'calendar', data.upcoming, renderUpcoming, 'No upcoming events this week.')}
      ${section('meals', 'Planned meals', 'meals', data.meals, meal => `<article class="card domain-row">
        <strong>${h(meal.title)}</strong><p class="item-detail">${h([meal.slot, meal.servings ? `${meal.servings} servings` : '', meal.details].filter(Boolean).join(' · '))}</p>
        </article>`, 'No meals planned today.' )}
    </div>
    <div>
      ${section('chores', 'Today’s chores', 'tasks', [...data.scheduledChores, ...data.chores], renderTask, 'No chores due today.')}
      ${data.overdue.length || data.scheduledOverdue.length ? section('overdue', 'Overdue chores', 'tasks', [...data.scheduledOverdue, ...data.overdue], renderTask, 'No overdue chores.') : ''}
      ${data.unscheduled.length ? section('unscheduled', 'Chores without a due date', 'tasks', data.unscheduled, renderTask, 'No chores without a due date.') : ''}
      ${data.maintenance?.length ? section('maintenance', 'Home maintenance due', 'maintenance', data.maintenance, item => `<article class="card row"><div class="item-main"><strong>${h(item.title)}</strong><div class="item-detail">${h(item.dueOn)}${item.assignedName ? ` · ${h(item.assignedName)}` : ''}${item.season ? ` · ${h(item.season)} season` : ''}</div></div></article>`, '') : ''}
      ${data.vehicleReminders?.length ? section('vehicles', 'Vehicle reminders', 'vehicles', data.vehicleReminders, item => `<article class="card row"><div class="item-main"><strong>${h(item.nickname || `${item.make} ${item.model}`)} · ${h(item.serviceType)}</strong><div class="item-detail">${item.dueOn ? `Due ${h(item.dueOn)}` : ''}${item.dueOdometer != null ? `${item.dueOn ? ' · ' : ''}${item.dueOdometer.toLocaleString()} miles` : ''}</div></div></article>`, '') : ''}
      ${section('shopping', 'Shopping summary', 'shopping', data.shopping, list =>
        `<button class="card row dashboard-shopping" data-dashboard-list="${h(list.id)}">${h(list.name)} <strong>${list.open} to get</strong></button>`, 'No items on the shopping lists.')}
      ${visible.has('rewards') ? `<section>
        <div class="section-head"><h2>Reward balances</h2><button class="text-button" data-nav="rewards">Rewards →</button></div>
        ${renderBalances(data.balances)}
      </section>` : ''}
    </div>
  </div>`;
}
