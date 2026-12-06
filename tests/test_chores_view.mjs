import assert from 'node:assert/strict';
import { choresView } from '../app/static/chores.js';

const occurrence = {
  id: 'occurrence-1', title: 'Read together', due_date: '2026-12-02',
  member_name: 'Child', status: 'pending',
};
const state = {
  filters: { dateFrom: '2026-01-01', dateTo: '2026-12-02', status: 'pending', member: 'child' },
  entries: [occurrence], nextCursor: '2026-12-01:123e4567-e89b-42d3-a456-123456789012',
  loading: false,
};
const members = [
  { id: 'owner', display_name: 'Owner', role: 'owner' },
  { id: 'child', display_name: 'Child', role: 'child' },
];
const adultView = choresView({ scheduled: [], history: [] }, '2026-12-02', '2026-12-02',
  'adult', [], () => '', false, false, false, { historySearch: state, members });
const childView = choresView({ scheduled: [], history: [] }, '2026-12-02', '2026-12-02',
  'child', [], () => '', false, false, false, { historySearch: state, members });

assert.match(adultView, /Search completion history/, 'chore history offers an explicit filter/search workflow');
assert.match(adultView, /name="dateFrom"[^>]*value="2026-01-01"/, 'history preserves its starting date filter');
assert.match(adultView, /name="dateTo"[^>]*value="2026-12-02"/, 'history preserves its ending date filter');
assert.match(adultView, /<select name="status">/, 'the status filter is available');
assert.match(adultView, /<option value="pending" selected>/, 'adults can filter pending completions');
assert.match(adultView, /name="member"/, 'adults can filter by household member');
assert.match(adultView, /Load older records/, 'cursor-paginated history offers another page');
assert.match(adultView, /Read together/, 'filtered history displays completion records');
assert.doesNotMatch(childView, /name="member"/, 'children cannot select another household member');

console.log('Chore history filters and pagination view passed.');
