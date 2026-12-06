import assert from 'node:assert/strict';
import { sixView } from '../app/static/six.js';

const view = sixView({ modelEnabled: true, jobs: [{
  id: 'proposal-1', kind: 'calendar', state: 'proposal', version: 1, hasImage: true,
  result: { kind: 'calendar', data: { events: [
    { title: 'School concert', start: '2027-03-09', end: '2027-03-10', allDay: true },
    { title: 'Class trip', start: '2027-03-11', end: '2027-03-12', allDay: true },
  ] } },
}] });

assert.match(view, /<option value="inventory">Inventory item<\/option>/,
  'inventory addition is an available Six action');
assert.match(view, /<option value="maintenance">Home maintenance<\/option>/,
  'home maintenance proposals are an available Six action');
assert.match(view, /id="six-recipe-import-help"[^>]*hidden/,
  'recipe import guidance starts hidden until Recipe extraction is selected');
assert.match(view, /Six reads only Recipe JSON-LD\. Review and edit the proposal before saving\./,
  'the recipe import guidance explains the one-page fetch and editable proposal boundary');

assert.match(view, /School concert/, 'the first proposed event is visible');
assert.match(view, /Class trip/, 'the second proposed event is visible');
assert.match(view, /All day · 2027-03-09/, 'one-day all-day events show a single date and an all-day label');
assert.doesNotMatch(view, /2027-03-09–2027-03-10/, 'the exclusive end date is not presented as an inclusive span');
assert.equal((view.match(/<li>/g) || []).length, 2, 'the full event batch is shown before confirmation');
assert.match(view, /data-six-decision="proposal-1" data-six-confirm="true"/, 'the batch has one explicit confirmation control');
assert.match(view, /data-six-edit="proposal-1"/, 'the pending calendar batch can be edited');
assert.match(view, /name="eventTitle_0"/, 'the calendar editor exposes its title');
assert.match(view, /name="eventStart_1"/, 'the calendar editor exposes every event in the batch');
assert.match(view, /Calendar dates read from an image may be wrong\. Check each date against the original before applying\./,
  'image-derived calendar proposals warn the adult to verify each OCR date');

const textCalendar = sixView({ modelEnabled: true, jobs: [{
  id: 'text-proposal', kind: 'calendar', state: 'proposal', version: 1, hasImage: false,
  result: { kind: 'calendar', data: { events: [
    { title: 'School concert', start: '2027-03-09', end: '2027-03-10', allDay: true },
  ] } },
}] });
assert.doesNotMatch(textCalendar, /Calendar dates read from an image may be wrong/,
  'plain-text calendar proposals do not show the image OCR warning');

const imageRecipe = sixView({ modelEnabled: true, jobs: [{
  id: 'image-recipe', kind: 'recipe', state: 'proposal', version: 1, hasImage: true,
  result: { kind: 'recipe', data: { title: 'Skillet Chickpeas', servings: 3,
    ingredients: [{ name: 'Chickpeas', quantity: '1', unit: 'can', category: '' }], instructions: 'Cook in a skillet.' } },
}] });
assert.match(imageRecipe,
  /Recipe details read from an image may be wrong\. Check ingredients and instructions against the original before applying\./,
  'image-derived recipe proposals ask the adult to verify fields against the source');

const textRecipe = sixView({ modelEnabled: true, jobs: [{
  id: 'text-recipe', kind: 'recipe', state: 'proposal', version: 1, hasImage: false,
  result: { kind: 'recipe', data: { title: 'Skillet Chickpeas', servings: 3,
    ingredients: [{ name: 'Chickpeas', quantity: '1', unit: 'can', category: '' }], instructions: 'Cook in a skillet.' } },
}] });
assert.doesNotMatch(textRecipe, /Recipe details read from an image may be wrong/,
  'plain-text recipe proposals do not show the image warning');

const editable = sixView({ modelEnabled: false, jobs: [
  { id: 'grocery-1', kind: 'grocery', state: 'proposal', version: 3,
    result: { kind: 'grocery', data: { items: [{ title: 'Oats', quantity: '2 bags', category: '' }] } } },
  { id: 'chore-1', kind: 'chore', state: 'proposal', version: 1,
    result: { kind: 'chore', data: { title: 'Set the table', start: '2027-03-09', repeat: 'once', routine: 'anytime',
      points: 0, approvalRequired: true, assignees: [] } } },
  { id: 'recipe-1', kind: 'recipe', state: 'proposal', version: 2,
    result: { kind: 'recipe', data: { title: 'Pancakes', servings: 4, instructions: 'Mix and cook.',
      ingredients: [{ name: 'Bananas', quantity: '', unit: '', category: '' }] } } },
  { id: 'meal-1', kind: 'meal', state: 'proposal', version: 1,
    result: { kind: 'meal', data: { title: 'Soup', date: '2027-03-09', slot: 'dinner', servings: 4, recipeId: '' } } },
  { id: 'inventory-1', kind: 'inventory', state: 'proposal', version: 1,
    result: { kind: 'inventory', data: { title: 'Rice', location: 'pantry', quantity: '2', unit: 'bags', threshold: '1' } } },
  { id: 'maintenance-1', kind: 'maintenance', state: 'proposal', version: 1,
    result: { kind: 'maintenance', data: { title: 'Replace filter', category: 'hvac', assetTitle: 'HVAC',
      location: '', instructions: '', assetNotes: '', frequency: 'monthly', intervalCount: 3,
      dueOn: '2027-03-09', season: '', assignedTo: '', estimatedCostCents: 0 } } },
] }, [{ id: 'kid', display_name: 'Kid', role: 'child', disabled_at: null }]);
for (const id of ['grocery-1', 'chore-1', 'recipe-1', 'meal-1', 'inventory-1', 'maintenance-1']) {
  assert.match(editable, new RegExp(`data-six-edit="${id}"`), `${id} proposal remains editable without model inference`);
}
assert.match(editable, /name="ingredientQuantity_0" value=""/, 'unmeasured recipe amounts remain blank in the editor');
assert.match(editable, /name="choreAssignee" value="kid"/, 'chore proposal editor can change its household member assignment');
assert.match(editable, /name="mealDate" value="2027-03-09"/, 'meal proposal date can be edited');
assert.match(editable, /name="inventoryLocation"/, 'inventory proposal location can be edited');
assert.match(editable, /name="maintenanceDueOn" value="2027-03-09"/, 'maintenance proposal due date can be edited');
assert.match(editable, /name="maintenanceAssignedTo"/, 'maintenance proposal assignment is editable');
assert.match(editable, /name="maintenanceFrequency"/, 'maintenance recurrence is editable');
assert.match(editable, /name="maintenanceEstimatedCost" value="0"/, 'maintenance estimated cost stays in exact cents');

const clarification = sixView({ modelEnabled: true, jobs: [{
  id: 'clarify-1', kind: 'calendar', state: 'clarification', version: 2,
  result: { message: 'What exact date should I use?' },
}] });
assert.match(clarification, /Need more information/, 'clarification has a readable status');
assert.match(clarification, /What exact date should I use\?/, 'the assistant question is visible');
assert.doesNotMatch(clarification, /data-six-confirm="true"/, 'clarification cannot be applied as a mutation');
assert.doesNotMatch(clarification, /data-six-edit=/, 'clarification is not editable as an action');

console.log('Six multi-event proposal and clarification view checks passed.');
