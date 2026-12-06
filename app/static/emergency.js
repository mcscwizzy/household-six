import { escapeHtml as h } from './html.js';

const categories = [
  ['emergency_contact', 'Emergency contact'], ['trusted_contact', 'Trusted contact'],
  ['utility', 'Utility shutoff'], ['procedure', 'Emergency procedure'], ['medical', 'Allergy / medical'],
];
const categoryLabel = value => categories.find(([id]) => id === value)?.[1] || 'Emergency information';
const categorySelect = (value = 'emergency_contact') => `<select name="category">${categories.map(([id, label]) =>
  `<option value="${id}" ${id === value ? 'selected' : ''}>${label}</option>`).join('')}</select>`;

function recordFields(record = {}) {
  return `<label class="field">Category${categorySelect(record.category)}</label>
    <label class="field">Title<input name="title" maxlength="120" value="${h(record.title || '')}" required></label>
    <label class="field">Contact name<input name="contactName" maxlength="100" value="${h(record.contactName || '')}" placeholder="Required for contact records"></label>
    <label class="field">Relationship<input name="relationship" maxlength="100" value="${h(record.relationship || '')}"></label>
    <label class="field">Phone<input name="phone" maxlength="80" inputmode="tel" value="${h(record.phone || '')}" placeholder="Required for contact records"></label>
    <label class="field">Address or location<input name="address" maxlength="300" value="${h(record.address || '')}"></label>
    <label class="field">Instructions or information<textarea name="details" maxlength="8000" placeholder="Required for utilities, procedures, and medical information">${h(record.details || '')}</textarea></label>`;
}

export function emergencyView(data, canManage) {
  const records = data?.records || [];
  return `<header class="greeting"><div><div class="eyebrow">Adults only · local household records</div><h1>Emergency information</h1>
    <p class="subtle">Keep contacts, shutoff instructions, procedures and family-provided medical notes together.</p></div></header>
    ${canManage ? `<form class="card form emergency-form" id="emergency-create"><h2>Add emergency information</h2>${recordFields()}
      <button class="primary">Save emergency information</button></form>` : '<p class="notice error">This account cannot access emergency information.</p>'}
    <section class="emergency-list"><h2>Household records</h2>${records.length ? `<div class="list">${records.map(record => `<article class="card domain-row">
      <div class="actions"><div><h3>${h(record.title)}</h3><span class="badge">${h(categoryLabel(record.category))}</span></div>
        ${canManage ? `<button class="secondary danger" data-emergency-archive="${h(record.id)}" data-version="${record.version}">Archive</button>` : ''}</div>
      ${record.contactName || record.phone || record.address ? `<p class="item-detail">${[record.contactName, record.relationship, record.phone, record.address].filter(Boolean).map(h).join(' · ')}</p>` : ''}
      ${record.details ? `<p class="emergency-details">${h(record.details)}</p>` : ''}
      ${canManage ? `<details data-panel="emergency-edit-${h(record.id)}"><summary>Edit record</summary><form class="form emergency-form" data-emergency-edit="${h(record.id)}">
        <input type="hidden" name="expectedVersion" value="${record.version}">${recordFields(record)}<button class="secondary">Save changes</button></form></details>` : ''}
    </article>`).join('')}</div>` : '<p class="empty">No emergency information has been added.</p>'}</section>`;
}
