import assert from 'node:assert/strict';
import { sixView } from '../app/static/six.js';

const view = sixView({ modelEnabled: true, jobs: [{
  id: 'proposal-1', kind: 'calendar', state: 'proposal', version: 1,
  result: { kind: 'calendar', data: { events: [
    { title: 'School concert', start: '2027-03-09', end: '2027-03-10', allDay: true },
    { title: 'Class trip', start: '2027-03-11', end: '2027-03-12', allDay: true },
  ] } },
}] });

assert.match(view, /School concert/, 'the first proposed event is visible');
assert.match(view, /Class trip/, 'the second proposed event is visible');
assert.match(view, /All day · 2027-03-09/, 'one-day all-day events show a single date and an all-day label');
assert.doesNotMatch(view, /2027-03-09–2027-03-10/, 'the exclusive end date is not presented as an inclusive span');
assert.equal((view.match(/<li>/g) || []).length, 2, 'the full event batch is shown before confirmation');
assert.match(view, /data-six-decision="proposal-1" data-six-confirm="true"/, 'the batch has one explicit confirmation control');

const clarification = sixView({ modelEnabled: true, jobs: [{
  id: 'clarify-1', kind: 'calendar', state: 'clarification', version: 2,
  result: { message: 'What exact date should I use?' },
}] });
assert.match(clarification, /Need more information/, 'clarification has a readable status');
assert.match(clarification, /What exact date should I use\?/, 'the assistant question is visible');
assert.doesNotMatch(clarification, /data-six-confirm="true"/, 'clarification cannot be applied as a mutation');

console.log('Six multi-event proposal and clarification view checks passed.');
