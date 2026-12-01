import { escapeHtml as h } from './html.js';

const ADULTS = new Set(['owner', 'admin', 'adult']);

function visibilityOptions(current = 'family') {
  return [['family', 'Share with family'], ['private', 'Only me']]
    .map(([value, label]) => `<option value="${value}" ${current === value ? 'selected' : ''}>${label}</option>`).join('');
}

function noteForm(target, notes) {
  const note = notes.find(item => item.devotionalId === target.devotionalId && item.planDayId === target.planDayId);
  return `<form class="form devotional-form devotional-note-form" data-note-devotional="${h(target.devotionalId || '')}" data-note-day="${h(target.planDayId || '')}">
    ${note ? `<input type="hidden" name="expectedVersion" value="${note.version}">` : ''}
    <label class="field">My private note<textarea name="note" maxlength="4000" required>${h(note?.note || '')}</textarea></label>
    <button class="secondary">${note ? 'Update my note' : 'Save my note'}</button></form>`;
}

export function planDayField(day, number) {
  return `<fieldset data-plan-day><legend>Day ${number}</legend>
    <label class="field">Scripture reference<input name="scriptureReference" maxlength="160" value="${h(day?.scriptureReference || '')}" required></label>
    <label class="field">Prompt or family notes<textarea name="content" maxlength="4000">${h(day?.content || '')}</textarea></label>
    <button type="button" class="secondary danger" data-plan-remove-day aria-label="Remove day ${number}">Remove day</button>
    </fieldset>`;
}

export function devotionalView(data, role, memberId, today) {
  const adults = ADULTS.has(role);
  const devotionals = data?.devotionals || [];
  const plans = data?.plans || [];
  const prayers = data?.prayers || [];
  const notes = data?.notes || [];
  const devotionalCards = devotionals.length ? devotionals.map(item => `<article class="card devotional-card">
    <div class="actions"><div><h2>${h(item.title)}</h2><div class="badge">${h(item.visibility)} · ${h(item.scriptureReference)}</div></div>
      ${adults ? `<button class="secondary danger" data-devotional-archive="${h(item.id)}" data-version="${item.version}">Archive</button>` : ''}</div>
    <p class="devotional-content">${h(item.content)}</p>
    ${noteForm({ devotionalId: item.id }, notes)}</article>`).join('') : '<p class="empty">No readings saved yet. Adults can add a family reading below.</p>';
  const planCards = plans.length ? plans.map(plan => `<article class="card devotional-card">
    <div class="actions"><div><h2>${h(plan.title)}</h2><div class="badge">Starts ${h(plan.startOn)} · ${h(plan.visibility)}</div></div>
      ${adults ? `<button class="secondary danger" data-plan-archive="${h(plan.id)}" data-version="${plan.version}">Archive</button>` : ''}</div>
    ${adults ? `<details class="plan-edit-details" data-plan-edit><summary>Edit reading plan</summary>
      <form class="form devotional-form devotional-plan-edit-form" data-plan-update="${h(plan.id)}" data-initial-day-count="${plan.days.length}">
        <input type="hidden" name="expectedVersion" value="${plan.version}">
        <label class="field">Plan name<input name="title" maxlength="120" value="${h(plan.title)}" required></label>
        <label class="field">Start date<input name="startOn" type="date" value="${h(plan.startOn)}" required></label>
        <label class="field">Visibility<select name="visibility">${visibilityOptions(plan.visibility)}</select></label>
        <div class="reading-plan-days" data-plan-day-list>${plan.days.map((day, index) => planDayField(day, index + 1)).join('')}</div>
        <button type="button" class="secondary" data-plan-add-day ${plan.days.length >= 365 ? 'disabled' : ''}>Add a reading day</button>
        <p class="item-detail">Saved private notes and progress stay with their day. A day with a note or progress cannot be removed.</p>
        <button class="primary">Save plan changes</button></form></details>` : ''}
    ${adults ? `<form class="form devotional-form devotional-reminder-form" data-plan-reminder="${h(plan.id)}">
      <input type="hidden" name="expectedVersion" value="${plan.version}">
      <label class="field">Daily reminder time (optional)<input name="reminderTime" type="time" value="${h(plan.reminderTime || '')}"></label>
      <p class="item-detail">Starts on the plan start date and ends after its final reading. Private plans remind only their author.</p>
      <button class="secondary">Save reminder</button></form>` : ''}
    <div class="list reading-days">${plan.days.map(day => `<article class="reading-day">
      <div class="actions"><div><strong>Day ${day.dayNumber} · ${h(day.scriptureReference)}</strong>${day.content ? `<p>${h(day.content)}</p>` : ''}</div>
        <button class="check ${day.completed ? 'done' : ''}" data-reading-progress="${h(plan.id)}" data-day="${day.dayNumber}"
          data-version="${day.version}" data-completed="${day.completed ? 'true' : 'false'}"
          aria-label="${day.completed ? 'Mark incomplete' : 'Complete'} day ${day.dayNumber}">${day.completed ? '✓' : ''}</button></div>
      ${day.completedAt ? `<div class="item-detail">Completed ${h(day.completedAt.slice(0, 10))}</div>` : ''}
      ${noteForm({ planDayId: day.id }, notes)}</article>`).join('')}</div></article>`).join('') : '<p class="empty">No reading plans yet.</p>';
  const prayerCards = prayers.length ? prayers.map(prayer => {
    const own = prayer.createdBy === memberId;
    const canAnswer = own || adults && prayer.visibility === 'family';
    return `<article class="card devotional-card"><div class="actions"><div><h2>${h(prayer.title)}</h2><div class="badge">${h(prayer.visibility)}${prayer.answeredOn ? ` · Answered ${h(prayer.answeredOn)}` : ''}</div></div>
      ${own || canAnswer ? `<button class="secondary danger" data-prayer-archive="${h(prayer.id)}" data-version="${prayer.version}">Archive</button>` : ''}</div>
      ${prayer.details ? `<p class="devotional-content">${h(prayer.details)}</p>` : ''}
      ${prayer.answerNote ? `<p class="item-detail">${h(prayer.answerNote)}</p>` : ''}
      ${canAnswer ? `<form class="form devotional-form devotional-answer-form" data-prayer-answer="${h(prayer.id)}"><input type="hidden" name="expectedVersion" value="${prayer.version}">
        <label class="field">${prayer.answeredOn ? 'Update answer date' : 'Answered on'}<input type="date" name="answeredOn" value="${h(prayer.answeredOn || today)}"></label>
        <label class="field">Answer note<textarea name="answerNote" maxlength="2000">${h(prayer.answerNote || '')}</textarea></label>
        <button class="secondary">${prayer.answeredOn ? 'Update answered prayer' : 'Mark answered'}</button></form>` : ''}</article>`;
  }).join('') : '<p class="empty">No prayer requests yet.</p>';
  return `<header class="greeting"><div><div class="eyebrow">Family reflection</div><h1>Devotional & prayer</h1>
    <p class="subtle">Use scripture references and text your household provides. No Bible translation is bundled.</p></div></header>
    ${adults ? `<form class="card form devotional-form" id="devotional-create"><h2>Share a reading</h2>
      <label class="field">Title<input name="title" maxlength="120" required></label>
      <label class="field">Scripture reference<input name="scriptureReference" maxlength="160" required placeholder="Psalm 23:1–6"></label>
      <label class="field">Reading or reflection<textarea name="content" maxlength="12000" required></textarea></label>
      <label class="field">Visibility<select name="visibility">${visibilityOptions()}</select></label><button class="primary">Save reading</button></form>
    <form class="card form devotional-form" id="reading-plan-create"><h2>Make a reading plan</h2>
      <label class="field">Plan name<input name="title" maxlength="120" required></label>
      <label class="field">Start date<input name="startOn" type="date" value="${h(today)}" required></label>
      <label class="field">Visibility<select name="visibility">${visibilityOptions()}</select></label>
      <label class="field">Daily reminder time (optional)<input name="reminderTime" type="time"><span class="item-detail">Family plans remind active household members. Private plans remind only you.</span></label>
      <div class="reading-plan-days"><fieldset><legend>Day 1</legend><label class="field">Scripture reference<input name="reference1" maxlength="160" required></label><label class="field">Prompt or family notes<textarea name="content1" maxlength="4000"></textarea></label></fieldset>
      <fieldset><legend>Day 2</legend><label class="field">Scripture reference<input name="reference2" maxlength="160" required></label><label class="field">Prompt or family notes<textarea name="content2" maxlength="4000"></textarea></label></fieldset></div>
      <button class="primary">Save reading plan</button></form>` : ''}
    <section class="devotional-section"><h2>Readings</h2><div class="list">${devotionalCards}</div></section>
    <section class="devotional-section"><h2>Family reading plans</h2><div class="list">${planCards}</div></section>
    <section class="devotional-section"><h2>Prayer requests</h2>
      <form class="card form devotional-form" id="prayer-create"><label class="field">Request<input name="title" maxlength="120" required></label>
        <label class="field">Details<textarea name="details" maxlength="4000"></textarea></label>
        <label class="field">Visibility<select name="visibility">${visibilityOptions()}</select></label><button class="primary">Add prayer request</button></form>
      <div class="list">${prayerCards}</div></section>`;
}
