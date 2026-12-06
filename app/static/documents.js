import { escapeHtml as h } from './html.js';

const categories = [
  ['identity', 'Identity'], ['insurance', 'Insurance'], ['medical', 'Medical'], ['home', 'Home'],
  ['vehicle', 'Vehicle'], ['school', 'School'], ['other', 'Other'],
];
const categoryName = value => categories.find(([id]) => id === value)?.[1] || 'Other';
function categorySelect(value = 'other') {
  return `<select name="category">${categories.map(([id, label]) => `<option value="${id}" ${value === id ? 'selected' : ''}>${label}</option>`).join('')}</select>`;
}
function categoryFilter(value = '') {
  return `<select name="category"><option value="" ${!value ? 'selected' : ''}>All categories</option>${categories.map(([id, label]) => `<option value="${id}" ${value === id ? 'selected' : ''}>${label}</option>`).join('')}</select>`;
}
function scopeSelect(value = 'household') {
  return `<select name="accessScope"><option value="household" ${value === 'household' ? 'selected' : ''}>Household members</option>
    <option value="adults" ${value === 'adults' ? 'selected' : ''}>Adults only</option></select>`;
}
function targetSelect(targets = []) {
  return `<select name="attachment"><option value="">No attachment</option>${targets.map(target =>
    `<option value="${h(target.type)}|${h(target.id)}">${h({event:'Event',maintenance:'Maintenance',vehicle:'Vehicle'}[target.type])}: ${h(target.title)}</option>`).join('')}</select>`;
}

function metadataFields(document) {
  return `<label class="field">Title<input name="title" maxlength="120" value="${h(document.title || '')}" required></label>
    <label class="field">Category${categorySelect(document.category)}</label>
    <label class="field">Access${scopeSelect(document.accessScope)}</label>
    <label class="field">Description<textarea name="description" maxlength="2000">${h(document.description || '')}</textarea></label>`;
}

export function documentsView(data, targets, canManage, query = '', category = '') {
  const documents = data?.documents || [];
  return `<header class="greeting"><div><div class="eyebrow">Authenticated local files</div><h1>Documents</h1>
    <p class="subtle">Files stay on this household server. Medical documents are restricted to adults.</p></div></header>
    <form class="card document-search" id="document-search"><label class="field">Search titles, file names or notes<input name="q" maxlength="120" value="${h(query)}"></label>
      <label class="field">Category${categoryFilter(category)}</label>
      <button class="secondary">Search documents</button></form>
    ${canManage ? `<form class="card form document-form" id="document-upload"><h2>Add a document</h2>${metadataFields({category:'other',accessScope:'household'})}
      <label class="field">File<input name="file" type="file" accept="application/pdf,image/png,image/jpeg,image/webp" required><span class="item-detail">PDF, PNG, JPEG or WebP · up to 10 MB. SVG files are not accepted.</span></label>
      <label class="field">Attach to a household record${targetSelect(targets)}</label>
      <button class="primary">Upload document</button></form>` : ''}
    <section class="document-list"><h2>Saved documents</h2>${documents.length ? `<div class="list">${documents.map(document => `<article class="card domain-row document-card">
      <div class="actions"><div><h3>${h(document.title)}</h3><div class="actions"><span class="badge">${h(categoryName(document.category))}</span><span class="badge">${document.accessScope === 'adults' ? 'Adults only' : 'Household'}</span></div></div>
        <a class="secondary button-link" href="${h(document.downloadUrl)}">Download</a></div>
      ${document.contentType.startsWith('image/') ? `<img class="document-preview" src="${h(document.previewUrl)}" alt="Preview of ${h(document.title)}" loading="lazy">` : `<iframe class="document-pdf-preview" src="${h(document.previewUrl)}" title="Preview of ${h(document.title)}" sandbox="" loading="lazy" referrerpolicy="no-referrer"></iframe>`}
      <p class="item-detail">${h(document.originalName)} · ${Math.ceil(document.sizeBytes / 1024)} KB</p>
      ${document.description ? `<p class="document-description">${h(document.description)}</p>` : ''}
      ${document.attachments?.length ? `<p class="item-detail">Attached to ${document.attachments.map(link => `${h({event:'Event',maintenance:'Maintenance',vehicle:'Vehicle'}[link.type])}: ${h(link.targetTitle)}`).join(' · ')}</p>` : ''}
      ${canManage ? `<details data-panel="document-edit-${h(document.id)}"><summary>Edit metadata</summary><form class="form document-form" data-document-edit="${h(document.id)}">
        <input type="hidden" name="expectedVersion" value="${document.version}">${metadataFields(document)}<button class="secondary">Save metadata</button></form></details>
        <button class="secondary danger" data-document-archive="${h(document.id)}" data-version="${document.version}">Archive</button>` : ''}
    </article>`).join('')}</div>` : '<p class="empty">No documents match this search.</p>'}</section>`;
}
