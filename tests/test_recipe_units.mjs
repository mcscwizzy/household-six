import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { mealForm, mealView, recipesView } from '../app/static/meals.js';
import { formatRecipeIngredient } from '../app/static/recipe-units.js';

const html = recipesView([{
  id: 'family-soup', title: 'Family soup', servings: 4, instructions: 'Cook gently.',
  ingredients: [{ quantity: 1, unit: 'cup', name: 'broth' },
    { quantity: 2, unit: 'handfuls', name: 'greens' }],
}], true, 'adult');
const restoredDisplayHtml = recipesView([{
  id: 'family-soup', title: 'Family soup', servings: 4, instructions: 'Cook gently.',
  ingredients: [{ quantity: 1, unit: 'cup', name: 'broth' }],
}], true, 'adult', '', '', { 'family-soup': { unitSystem: 'metric', servings: 8 } });
const serviceWorker = readFileSync(new URL('../app/static/sw.js', import.meta.url), 'utf8');
const newMealForm = mealForm(null, [], '2026-12-07');
const leftoverMealForm = mealForm({ id: 'leftovers', leftover: true, day: '2026-12-07', slot: 'lunch' }, [], '2026-12-07');
const leftoverPlan = mealView({ weekStart: '2026-12-07', weekEnd: '2026-12-14', meals: [
  { id: 'leftovers', title: 'Roast chicken', day: '2026-12-07', slot: 'lunch', leftover: true },
] }, false, 'default');

assert.match(newMealForm, /name="leftover" type="checkbox"/,
  'new meal forms should let a household mark an entry as leftovers');
assert.match(leftoverMealForm, /name="leftover" type="checkbox" checked/,
  'editing a leftover meal should retain its saved state');
assert.match(leftoverPlan, /Leftovers/,
  'the meal plan should identify an entry marked as leftovers');

assert.match(html, /Ingredient units/,
  'recipe cards should let a cook choose saved, US, or metric units');
assert.match(html, /<option value="metric"[^>]*>Metric<\/option>/,
  'recipe cards should expose metric ingredient units');
assert.match(html, /data-base-unit="cup"/,
  'the original unit should remain available for display-only conversion');
assert.match(html, /data-base-unit="handfuls"/,
  'unknown ingredient units should remain available without a guessed conversion');
assert.match(restoredDisplayHtml, /<option value="metric" selected>Metric<\/option>/,
  'a recipe rerender should retain the selected display unit');
assert.match(restoredDisplayHtml, /value="8" data-recipe-scale="4"/,
  'a recipe rerender should retain the requested serving scale without changing its base servings');
assert.equal((restoredDisplayHtml.match(/473\.18 ml/g) || []).length, 2,
  'both the recipe card and cooking mode should render retained display choices');
const shellCacheVersion = Number(serviceWorker.match(/household-six-shell-v(\d+)/)?.[1]);
assert.ok(Number.isInteger(shellCacheVersion) && shellCacheVersion >= 46,
  'the shell cache should be versioned after static shell changes');
assert.match(serviceWorker, /'\/recipe-units\.js'/,
  'the offline shell should precache the recipe units module imported by the app');
assert.equal(formatRecipeIngredient(1, 'cup', 4, 4, 'metric'), '236.59 ml');
assert.equal(formatRecipeIngredient(1, 'cup', 8, 4, 'metric'), '473.18 ml',
  'unit conversion should happen after serving scaling');
assert.equal(formatRecipeIngredient(1000, 'ml', 4, 4, 'us'), '4.23 cups');
assert.equal(formatRecipeIngredient(500, 'g', 4, 4, 'us'), '1.1 lb');
assert.equal(formatRecipeIngredient(2, 'handfuls', 8, 4, 'metric'), '4 handfuls',
  'custom units should scale while keeping their saved label');
assert.equal(formatRecipeIngredient('', 'cup', 8, 4, 'metric'), 'cup',
  'unmeasured ingredients must stay unmeasured instead of becoming a zero amount');
assert.equal(formatRecipeIngredient(1, 'cup', 8, 4, 'saved'), '2 cup',
  'saved mode should preserve the user-provided unit');
