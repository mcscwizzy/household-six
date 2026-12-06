import assert from 'node:assert/strict';
import { devotionalView } from '../app/static/devotional.js';

const view = devotionalView({ plans: [{
  id: 'family-plan', title: 'Morning reading', startOn: '2026-12-01', visibility: 'family',
  version: 4, reminderTime: '08:15', days: [
    { id: 'day-one', dayNumber: 1, scriptureReference: 'Psalm 1', content: 'Read together.', completed: false, version: 1 },
    { id: 'day-two', dayNumber: 2, scriptureReference: 'Psalm 2', content: 'Talk together.', completed: false, version: 1 },
  ],
}] }, 'owner', 'owner', '2026-12-01');

assert.match(view, /data-plan-update="family-plan"/, 'adults can open an existing reading plan for editing');
assert.match(view, /name="title"[^>]*value="Morning reading"/, 'the edit form is prefilled with the plan title');
assert.match(view, /name="startOn"[^>]*value="2026-12-01"/, 'the edit form is prefilled with its start date');
assert.match(view, /value="Psalm 1"/, 'the edit form includes the first scripture reference');
assert.match(view, /Read together\./, 'the edit form includes existing user-authored reading content');
assert.equal((view.match(/data-plan-day(?=\s|>)/g) || []).length, 2, 'all existing days are represented without truncation');
assert.match(view, /data-plan-add-day/, 'the edit form can append a reading day');
assert.match(view, /data-plan-remove-day/, 'the edit form can remove a reading day');
assert.match(view, /value="08:15"/, 'the existing reminder remains visible on the plan card');

const childView = devotionalView({ plans: [{ id: 'family-plan', title: 'Morning reading', startOn: '2026-12-01',
  visibility: 'family', version: 4, reminderTime: '08:15', days: [] }] }, 'child', 'child', '2026-12-01');
assert.doesNotMatch(childView, /data-plan-update/, 'children cannot edit reading plans');
