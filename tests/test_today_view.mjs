import assert from 'node:assert/strict';
import { dashboardView, TODAY_SECTIONS } from '../app/static/dashboard.js';

const order = ['chores', 'appointments', 'upcoming', 'meals', 'overdue', 'unscheduled',
  'maintenance', 'vehicles', 'shopping', 'rewards'];
const data = {
  date: '2026-12-02', appointments: [], upcoming: [], meals: [], chores: [], overdue: [],
  scheduledChores: [], scheduledOverdue: [], unscheduled: [], maintenance: [],
  vehicleReminders: [], shopping: [], balances: [],
  preferences: { visibleSections: TODAY_SECTIONS, sectionOrder: order },
};

const html = dashboardView(data, 'Home', false, () => '', () => '');
const orderedHeadings = [
  'Today’s chores', 'Today’s appointments', 'Upcoming events', 'Planned meals',
  'Shopping summary', 'Reward balances',
];
let last = -1;
for (const heading of orderedHeadings) {
  const position = html.indexOf(`<h2>${heading}</h2>`);
  assert.notEqual(position, -1, `${heading} is rendered`);
  assert.ok(position > last, `${heading} follows the saved Today section order`);
  last = position;
}

console.log('Today dashboard ordering view checks passed.');

const defaultHtml = dashboardView({ ...data, preferences: { visibleSections: TODAY_SECTIONS } },
  'Home', false, () => '', () => '');
assert.ok(defaultHtml.indexOf('<h2>Today’s appointments</h2>')
  < defaultHtml.indexOf('<h2>Upcoming events</h2>'), 'missing saved order uses the supported default');
