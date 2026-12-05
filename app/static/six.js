import { escapeHtml as h } from './html.js';

const TYPES = [['grocery','Grocery list'], ['calendar','Calendar events'], ['chore','Chore'],
  ['question','Household question'], ['inventory','Inventory item'], ['maintenance','Home maintenance'],
  ['recipe','Recipe extraction'], ['document','Document or image extraction']];
const STATUS = { queued: 'Queued', running: 'Processing', proposal: 'Review before saving', result: 'Result',
  clarification: 'Need more information', applied: 'Saved', dismissed: 'Dismissed', failed: 'Could not process' };

function preview(result) {
  if (!result) return '';
  if (result.message) return `<p>${h(result.message)}</p>`;
  if (result.lines) return result.lines.length ? `<ul>${result.lines.map(line => `<li>${h(line)}</li>`).join('')}</ul>` : '<p>No matching entries.</p>';
  if (result.extracted_text !== undefined) {
    return `<h3>${h(result.title || 'Extracted text')}</h3><p>${h(result.summary)}</p><p class="six-text">${h(result.extracted_text)}</p>`;
  }
  const fields = result.data;
  if (!fields) return '';
  if (result.kind === 'grocery') return `<ul>${fields.items.map(item => `<li>${h(item.title)} ${h(item.quantity)}</li>`).join('')}</ul>`;
  if (result.kind === 'meal') return `<h3>${h(fields.title)}</h3><p>${h(fields.date)} · ${h(fields.slot)} · ${h(fields.servings)} servings</p>`;
  if (result.kind === 'inventory') return `<h3>${h(fields.title)}</h3><p>${h(fields.location)} · ${h(fields.quantity)} ${h(fields.unit)}</p>
    ${fields.expiresOn ? `<p>Expires ${h(fields.expiresOn)}</p>` : ''}`;
  if (result.kind === 'maintenance') return `<h3>${h(fields.title)}</h3><p>${h(fields.assetTitle)} · due ${h(fields.dueOn)}</p>
    <p>${h(fields.frequency)}${fields.intervalCount > 1 ? ` · every ${h(fields.intervalCount)} periods` : ''}${fields.season ? ` · ${h(fields.season)}` : ''}</p>`;
  if (result.kind === 'calendar' && Array.isArray(fields.events)) return `<ul>${fields.events.map(item =>
    `<li><strong>${h(item.title)}</strong> · ${item.allDay ? `All day · ${h(item.start)}`
      : `${h(item.start)}${item.end ? `–${h(item.end)}` : ''}`}</li>`).join('')}</ul>`;
  const details = [fields.start, fields.end, fields.repeat, fields.routine,
    fields.servings ? `${fields.servings} servings` : ''].filter(Boolean);
  return `<h3>${h(fields.title)}</h3><p>${h(details.join(' · '))}</p>
    ${fields.ingredients ? `<ul>${fields.ingredients.map(item => `<li>${h(item.quantity)} ${h(item.unit)} ${h(item.name)}</li>`).join('')}</ul>` : ''}
    ${fields.instructions ? `<p class="six-text">${h(fields.instructions)}</p>` : ''}`;
}

function input(name, label, value, type = 'text', attributes = '') {
  return `<label class="field">${label}<input type="${type}" name="${name}" value="${h(value ?? '')}" ${attributes}></label>`;
}

function textarea(name, label, value, attributes = '') {
  return `<label class="field">${label}<textarea name="${name}" ${attributes}>${h(value ?? '')}</textarea></label>`;
}

function select(name, label, value, options) {
  return `<label class="field">${label}<select name="${name}">${options.map(([id, title]) =>
    `<option value="${h(id)}" ${value === id ? 'selected' : ''}>${h(title)}</option>`).join('')}</select></label>`;
}

function proposalEditor(job, members, saving) {
  const kind = job.result?.kind;
  const data = job.result?.data;
  if (!data || !['grocery', 'calendar', 'chore', 'recipe', 'meal', 'inventory', 'maintenance'].includes(kind)) return '';
  const controls = [];
  if (kind === 'grocery') {
    (data.items || []).forEach((item, index) => controls.push(`<fieldset class="six-edit-item">
      <legend>Grocery item ${index + 1}</legend>
      <label class="checkbox-field"><input type="checkbox" name="itemInclude_${index}" checked> Keep this item</label>
      ${input(`itemTitle_${index}`, 'Item', item.title, 'text', 'maxlength="120" required')}
      ${input(`itemQuantity_${index}`, 'Quantity', item.quantity, 'text', 'maxlength="40"')}
      ${input(`itemCategory_${index}`, 'Category', item.category, 'text', 'maxlength="60"')}
    </fieldset>`));
  } else if (kind === 'calendar') {
    const categories = [['general', 'General'], ['family', 'Family'], ['school', 'School'],
      ['appointment', 'Appointment'], ['birthday', 'Birthday'], ['anniversary', 'Anniversary'], ['other', 'Other']];
    (data.events || []).forEach((event, index) => controls.push(`<fieldset class="six-edit-item">
      <legend>Event ${index + 1}</legend>
      ${input(`eventTitle_${index}`, 'Title', event.title, 'text', 'maxlength="120" required')}
      ${input(`eventStart_${index}`, 'Start (date or local date/time)', event.start, 'text', 'maxlength="32" required')}
      ${input(`eventEnd_${index}`, 'End (exclusive date for all-day events)', event.end, 'text', 'maxlength="32" required')}
      <label class="checkbox-field"><input type="checkbox" name="eventAllDay_${index}" ${event.allDay ? 'checked' : ''}> All day</label>
      ${select(`eventCategory_${index}`, 'Category', event.category || 'general', categories)}
      ${textarea(`eventDetails_${index}`, 'Notes', event.details, 'maxlength="1000"')}
      <input type="hidden" name="eventCalendar_${index}" value="${h(event.calendarId || '')}">
      <input type="hidden" name="eventTimezone_${index}" value="${h(event.timezone || '')}">
      <input type="hidden" name="eventAssignee_${index}" value="${h(event.assignedTo || '')}">
    </fieldset>`));
  } else if (kind === 'chore') {
    const repeats = [['once', 'One time'], ['daily', 'Daily'], ['weekly', 'Weekly']];
    const routines = [['morning', 'Morning'], ['anytime', 'Anytime'], ['bedtime', 'Bedtime']];
    const selected = new Set(data.assignees || []);
    const activeMembers = members.filter(member => member.role !== 'display' && !member.disabled_at);
    controls.push(`<fieldset class="six-edit-item"><legend>Chore schedule</legend>
      ${input('choreTitle', 'Chore', data.title, 'text', 'maxlength="120" required')}
      ${textarea('choreDetails', 'Instructions', data.details, 'maxlength="1000"')}
      ${input('choreStart', 'Start date', data.start, 'date', 'required')}
      ${select('choreRepeat', 'Repeat', data.repeat || 'once', repeats)}
      ${select('choreRoutine', 'Routine', data.routine || 'anytime', routines)}
      ${input('chorePoints', 'Points', data.points ?? 0, 'number', 'min="0" max="10000" step="1" required')}
      <label class="checkbox-field"><input type="checkbox" name="choreApproval" ${data.approvalRequired ? 'checked' : ''}> Require adult approval when completed</label>
      <fieldset class="form"><legend>Assigned members</legend>${activeMembers.map(member =>
        `<label class="checkbox-field"><input type="checkbox" name="choreAssignee" value="${h(member.id)}" ${selected.has(member.id) ? 'checked' : ''}> ${h(member.display_name)}</label>`).join('') || '<p class="item-detail">No active assignable members.</p>'}</fieldset>
    </fieldset>`);
  } else if (kind === 'recipe') {
    controls.push(`<fieldset class="six-edit-item"><legend>Recipe</legend>
      ${input('recipeTitle', 'Title', data.title, 'text', 'maxlength="120" required')}
      ${input('recipeServings', 'Servings', data.servings, 'number', 'min="1" max="1000" step="1" required')}
      ${input('recipeTags', 'Tags (comma separated)', (data.tags || []).join(', '), 'text', 'maxlength="660"')}
      ${textarea('recipeInstructions', 'Instructions', data.instructions, 'maxlength="8000"')}
      ${textarea('recipeDetails', 'Notes', data.details, 'maxlength="1000"')}
      ${(data.ingredients || []).map((item, index) => `<fieldset class="six-edit-item">
        <legend>Ingredient ${index + 1}</legend>
        <label class="checkbox-field"><input type="checkbox" name="ingredientInclude_${index}" checked> Keep this ingredient</label>
        ${input(`ingredientName_${index}`, 'Ingredient', item.name, 'text', 'maxlength="120" required')}
        ${input(`ingredientQuantity_${index}`, 'Quantity (leave blank if unknown)', item.quantity, 'text', 'maxlength="12"')}
        ${input(`ingredientUnit_${index}`, 'Unit', item.unit, 'text', 'maxlength="30"')}
        ${input(`ingredientCategory_${index}`, 'Category', item.category, 'text', 'maxlength="60"')}
      </fieldset>`).join('')}
    </fieldset>`);
  } else if (kind === 'meal') {
    controls.push(`<fieldset class="six-edit-item"><legend>Planned meal</legend>
      ${input('mealTitle', 'Meal', data.title, 'text', 'maxlength="120" required')}
      ${input('mealDate', 'Date', data.date, 'date', 'required')}
      ${select('mealSlot', 'Meal slot', data.slot || 'dinner', [['breakfast', 'Breakfast'], ['lunch', 'Lunch'], ['dinner', 'Dinner'], ['snack', 'Snack']])}
      ${input('mealServings', 'Servings', data.servings, 'number', 'min="1" max="1000" step="1" required')}
      ${textarea('mealDetails', 'Notes', data.details, 'maxlength="1000"')}
      <input type="hidden" name="mealRecipeId" value="${h(data.recipeId || '')}">
    </fieldset>`);
  } else if (kind === 'inventory') {
    controls.push(`<fieldset class="six-edit-item"><legend>Inventory item</legend>
      ${input('inventoryTitle', 'Item', data.title, 'text', 'maxlength="120" required')}
      ${select('inventoryLocation', 'Location', data.location, [['pantry', 'Pantry'], ['refrigerator', 'Refrigerator'], ['freezer', 'Freezer']])}
      ${input('inventoryQuantity', 'Stock quantity', data.quantity, 'text', 'maxlength="12" required')}
      ${input('inventoryUnit', 'Unit', data.unit, 'text', 'maxlength="40"')}
      ${input('inventoryThreshold', 'Low-stock threshold', data.threshold, 'text', 'maxlength="12" required')}
      ${input('inventoryExpiresOn', 'Expiration date', data.expiresOn, 'date')}
      ${input('inventoryBarcode', 'Barcode', data.barcode, 'text', 'maxlength="128"')}
      ${textarea('inventoryDetails', 'Notes', data.details, 'maxlength="1000"')}
    </fieldset>`);
  } else if (kind === 'maintenance') {
    const frequencies = [['once', 'One time'], ['daily', 'Daily'], ['weekly', 'Weekly'], ['monthly', 'Monthly'],
      ['quarterly', 'Quarterly'], ['yearly', 'Yearly']];
    const seasons = [['', 'Any season'], ['spring', 'Spring'], ['summer', 'Summer'], ['fall', 'Fall'], ['winter', 'Winter']];
    const activeMembers = members.filter(member => member.role !== 'display' && !member.disabled_at);
    controls.push(`<fieldset class="six-edit-item"><legend>Home maintenance</legend>
      ${input('maintenanceTitle', 'Maintenance task', data.title, 'text', 'maxlength="120" required')}
      ${input('maintenanceCategory', 'Category', data.category, 'text', 'maxlength="40" required')}
      ${input('maintenanceAssetTitle', 'Asset', data.assetTitle, 'text', 'maxlength="120" required')}
      ${input('maintenanceLocation', 'Location', data.location, 'text', 'maxlength="120"')}
      ${input('maintenanceDueOn', 'Next due date', data.dueOn, 'date', 'required')}
      ${select('maintenanceFrequency', 'Repeat', data.frequency || 'once', frequencies)}
      ${input('maintenanceInterval', 'Interval count', data.intervalCount ?? 1, 'number', 'min="1" max="120" step="1" required')}
      ${select('maintenanceSeason', 'Season', data.season || '', seasons)}
      ${select('maintenanceAssignedTo', 'Assigned household member', data.assignedTo || '', [['', 'Unassigned'], ...activeMembers.map(member => [member.id, member.display_name])])}
      ${input('maintenanceEstimatedCost', 'Estimated cost (cents)', data.estimatedCostCents ?? 0, 'number', 'min="0" max="1000000000" step="1" required')}
      ${textarea('maintenanceInstructions', 'Instructions', data.instructions, 'maxlength="3000"')}
      ${textarea('maintenanceNotes', 'Asset notes', data.assetNotes, 'maxlength="2000"')}
    </fieldset>`);
  }
  return `<details class="six-proposal-editor" data-panel="six-edit-${h(job.id)}">
    <summary>Edit proposal before applying</summary>
    <form class="form six-edit-form" data-six-edit="${h(job.id)}" data-six-kind="${h(kind)}" data-six-version="${h(job.version)}">
      ${controls.join('')}
      <button class="secondary" type="submit" ${saving ? 'disabled' : ''}>Save proposal edits</button>
    </form>
  </details>`;
}

export function sixView(data, members = [], saving = false) {
  return `<header class="greeting"><h1>Six</h1></header>
    ${data?.modelEnabled ? `<form class="card form form-card" id="six-form">
      <label class="field">Action<select name="kind">${TYPES.map(([id,label]) => `<option value="${id}">${label}</option>`).join('')}</select></label>
      <label class="field">Request or source text<textarea name="text" maxlength="6000" placeholder="Add 2 bags of oats to groceries"></textarea></label>
      <p class="item-detail" id="six-recipe-import-help" hidden>Recipe import accepts a pasted card, Schema.org JSON-LD, or one public HTTPS recipe page. Sending the request fetches that page once; Six reads only Recipe JSON-LD. Review and edit the proposal before saving.</p>
      <label class="field" id="six-attachment-field" hidden>Optional file<input type="file" name="attachment" accept=".txt,.pdf,image/png,image/jpeg"></label>
      <button class="primary">Send to Six</button>
    </form>` : '<p class="subtle">Local model inference is disabled.</p>'}
    <div class="section-head"><h2>Requests</h2><button class="text-button" data-six-refresh>Refresh</button></div>
    <div class="list">${data?.jobs.length ? data.jobs.map(job => `<article class="card domain-row">
      <strong>${h(TYPES.find(([id]) => id === job.kind)?.[1] || ({ meal: 'Meal plan', inventory: 'Inventory item' }[job.kind] || 'Local integration'))}</strong>
      <p class="item-detail">${STATUS[job.state]}</p>
      ${preview(job.result)}
      ${job.kind === 'calendar' && job.state === 'proposal' && job.hasImage
        ? '<p class="notice">Calendar dates read from an image may be wrong. Check each date against the original before applying.</p>' : ''}
      ${job.kind === 'recipe' && job.state === 'proposal' && job.hasImage
        ? '<p class="notice">Recipe details read from an image may be wrong. Check ingredients and instructions against the original before applying.</p>' : ''}
      ${job.state === 'proposal' ? `<div class="actions">
        ${proposalEditor(job, members, saving)}
        <button type="button" class="primary" data-six-decision="${h(job.id)}" data-six-confirm="true">Apply proposal</button>
        <button type="button" class="secondary" data-six-decision="${h(job.id)}" data-six-confirm="false">Dismiss</button>
      </div>` : ''}
    </article>`).join('') : '<p class="empty">No recent requests.</p>'}</div>`;
}
