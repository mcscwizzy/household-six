import { escapeHtml as h } from './html.js';

const categories = { hvac: 'Heating and cooling', safety: 'Safety', lawn: 'Lawn', gutters: 'Gutters', water: 'Water', generator: 'Generator', septic: 'Septic', other: 'Other' };
const fuels = { gasoline: 'Gasoline', diesel: 'Diesel', hybrid: 'Hybrid', electric: 'Electric' };
const vehicleServicePresets = {
  tire: { title: 'Record tire maintenance', serviceType: 'Tire rotation', guidance: 'Use the interval recommended for your tires; no due interval is assumed.' },
  battery: { title: 'Record battery maintenance', serviceType: 'Battery inspection', guidance: 'Use the interval recommended for your battery; no due interval is assumed.' },
};
const categoryOptions = selected => Object.entries(categories).map(([key, label]) => `<option value="${key}" ${selected === key ? 'selected' : ''}>${label}</option>`).join('');
const cents = value => (Number(value || 0) / 100).toFixed(2);
const memberOptions = (members, selected) => `<option value="">Unassigned</option>${members.filter(member => member.role !== 'display').map(member => `<option value="${h(member.id)}" ${member.id === selected ? 'selected' : ''}>${h(member.display_name)}</option>`).join('')}`;

function maintenanceHistorySearchView(state) {
  const filters = state?.filters || { dateFrom: '', dateTo: '', category: '', asset: '' };
  const entries = state?.entries || [];
  return `<section class="card property-history-search" aria-labelledby="maintenance-history-heading">
    <h2 id="maintenance-history-heading">Search maintenance history</h2>
    <p class="item-detail">Filter completed work by date, category or asset. Older results load a page at a time.</p>
    <form id="maintenance-history-search-form" class="form property-history-filters">
      <label class="field">From<input type="date" name="dateFrom" value="${h(filters.dateFrom)}"></label>
      <label class="field">Through<input type="date" name="dateTo" value="${h(filters.dateTo)}"></label>
      <label class="field">Category<select name="category"><option value="">All categories</option>${Object.entries(categories).map(([key,label]) =>
        `<option value="${h(key)}" ${filters.category === key ? 'selected' : ''}>${h(label)}</option>`).join('')}</select></label>
      <label class="field">Asset<input name="asset" maxlength="120" value="${h(filters.asset)}" placeholder="Any asset"></label>
      <button class="secondary" type="submit" ${state?.loading ? 'disabled' : ''}>${state?.loading ? 'Searching…' : 'Search history'}</button>
    </form>
    ${state ? entries.length ? `<div class="list" aria-live="polite">${entries.map(entry => `<div class="domain-row">
      <div class="row"><strong>${h(entry.assetTitle)}</strong><span>${h(entry.performedOn)}</span></div>
      <p class="item-detail">${h(categories[entry.category] || entry.category)} · ${h(entry.performedByName || 'Household member')}</p>
      ${entry.notes ? `<p class="item-detail">${h(entry.notes)}</p>` : ''}<strong>$${cents(entry.costCents)}</strong>
    </div>`).join('')}</div>` : '<p class="empty" aria-live="polite">No maintenance completions match these filters.</p>' : '<p class="empty">Choose filters and search older completions.</p>'}
    ${state?.nextCursor ? `<button class="secondary" data-maintenance-history-more="${h(state.nextCursor)}" ${state.loading ? 'disabled' : ''}>Load older records</button>` : ''}
  </section>`;
}

export function maintenanceView(data, members, adult, historySearch = null) {
  const schedules = data?.schedules || [];
  const history = data?.history || [];
  return `<header class="greeting"><div><div class="eyebrow">Care for your home</div><h1>Maintenance</h1><div class="subtle">Schedules, instructions, assignments and completion history.</div></div>${adult ? '<button class="primary" data-property-open="maintenance">Add schedule</button>' : ''}</header>
    ${adult && data?.templates?.length ? `<details class="card domain-details"><summary>Suggested maintenance templates</summary><p class="item-detail">Templates are suggestions. A schedule is created only after you review and save it.</p><div class="actions">${data.templates.map(item => `<button class="secondary" data-maint-template="${h(item.title)}">${h(item.title)}</button>`).join('')}</div></details>` : ''}
    <div class="list">${schedules.length ? schedules.map(item => `<article class="card domain-row"><div class="row"><strong class="item-title">${h(item.title)}</strong><span class="badge">Due ${h(item.dueOn)}</span></div><p class="item-detail">${h([categories[item.category] || item.category, item.assetTitle, item.location, item.assignedName ? `Assigned to ${item.assignedName}` : '', item.season ? `${item.season} season` : '', item.frequency === 'once' ? 'One time' : `Every ${item.intervalCount} ${item.frequency}`].filter(Boolean).join(' · '))}</p>${item.instructions ? `<p>${h(item.instructions)}</p>` : ''}${item.notes ? `<p class="item-detail">${h(item.notes)}</p>` : ''}<div class="actions">${adult ? `<button class="primary" data-maint-complete="${h(item.id)}" data-version="${item.version}">Mark complete</button><button class="text-button" data-maint-edit="${h(item.id)}">Edit</button><button class="text-button danger" data-maint-archive="${h(item.id)}" data-version="${item.version}">Archive</button>` : ''}<span class="item-detail">${item.historyCount} completions · ${h(`$${cents(item.totalCostCents)} spent`)}</span></div></article>`).join('') : '<p class="empty">No maintenance schedules yet. Choose a template or add a schedule when you are ready.</p>'}</div>
    ${history.length ? `<details class="card domain-details"><summary>Recent completion history</summary><div class="list">${history.map(item => `<div class="row"><span>${h(item.assetTitle)} · ${h(item.performedOn)}${item.notes ? ` · ${h(item.notes)}` : ''}</span><strong>$${cents(item.costCents)}</strong></div>`).join('')}</div></details>` : ''}
    ${adult ? maintenanceHistorySearchView(historySearch) : ''}`;
}

export function maintenanceForm(item, members, templates = []) {
  const suggested = templates.find(template => template.title === item?.templateTitle);
  return `<header class="greeting"><h1>${item?.id ? 'Edit maintenance schedule' : 'New maintenance schedule'}</h1></header><form class="card form form-card" id="maintenance-form" data-record-id="${h(item?.id)}" data-version="${h(item?.version)}">
    <label class="field">Task<input name="title" maxlength="120" value="${h(item?.title || suggested?.title)}" required></label><label class="field">Asset name<input name="assetTitle" maxlength="120" value="${h(item?.assetTitle || suggested?.title)}" required></label>
    <label class="field">Category<select name="category">${categoryOptions(item?.category || suggested?.category || 'other')}</select></label><label class="field">Location<input name="location" maxlength="120" value="${h(item?.location)}"></label>
    <label class="field">Due date<input type="date" name="dueOn" value="${h(item?.dueOn)}" required></label><label class="field">Frequency<select name="frequency">${['once','daily','weekly','monthly','quarterly','yearly'].map(value => `<option value="${value}" ${(item?.frequency || suggested?.frequency || 'once') === value ? 'selected' : ''}>${value === 'once' ? 'One time' : value[0].toUpperCase() + value.slice(1)}</option>`).join('')}</select></label>
    <label class="field">Repeat interval<input type="number" name="intervalCount" min="1" max="120" value="${h(item?.intervalCount || 1)}" required></label><label class="field">Season<select name="season">${['','spring','summer','fall','winter'].map(value => `<option value="${value}" ${(item?.season || suggested?.season || '') === value ? 'selected' : ''}>${value || 'Any season'}</option>`).join('')}</select></label>
    <label class="field">Assign to<select name="assignedTo">${memberOptions(members, item?.assignedTo)}</select></label><label class="field">Estimated cost ($)<input name="estimatedCost" inputmode="decimal" pattern="[0-9]+(\\.[0-9]{1,2})?" value="${cents(item?.estimatedCostCents)}"></label>
    <label class="field">Instructions<textarea name="instructions" maxlength="3000">${h(item?.instructions)}</textarea></label><label class="field">Notes<textarea name="assetNotes" maxlength="2000">${h(item?.notes)}</textarea></label>
    <div class="actions"><button class="primary">Save schedule</button><button type="button" class="secondary" data-nav="maintenance">Cancel</button></div></form>`;
}

export function maintenanceCompleteForm(item, today) {
  return `<header class="greeting"><h1>Record completion</h1><p class="subtle">${h(item.title)}</p></header><form class="card form form-card" id="maintenance-complete-form" data-record-id="${h(item.id)}" data-version="${h(item.version)}">
    <label class="field">Completed on<input type="date" name="performedOn" value="${h(today)}" required></label><label class="field">Actual cost ($)<input name="cost" inputmode="decimal" pattern="[0-9]+(\\.[0-9]{1,2})?" value="${cents(item.estimatedCostCents)}"></label><label class="field">Notes<textarea name="notes" maxlength="2000"></textarea></label>
    <div class="actions"><button class="primary">Save completion</button><button type="button" class="secondary" data-nav="maintenance">Cancel</button></div></form>`;
}

function vehicleHistorySearchView(state, vehicles) {
  const filters = state?.filters || { dateFrom: '', dateTo: '', vehicle: '', serviceType: '' };
  const entries = state?.entries || [];
  return `<section class="card property-history-search" aria-labelledby="vehicle-history-heading">
    <h2 id="vehicle-history-heading">Search vehicle service history</h2>
    <p class="item-detail">Filter service records by date, vehicle or service name. Older results load a page at a time.</p>
    <form id="vehicle-history-search-form" class="form property-history-filters">
      <label class="field">From<input type="date" name="dateFrom" value="${h(filters.dateFrom)}"></label>
      <label class="field">Through<input type="date" name="dateTo" value="${h(filters.dateTo)}"></label>
      <label class="field">Vehicle<select name="vehicle"><option value="">All vehicles</option>${vehicles.map(vehicle =>
        `<option value="${h(vehicle.id)}" ${filters.vehicle === vehicle.id ? 'selected' : ''}>${h([vehicle.nickname, `${vehicle.year} ${vehicle.make} ${vehicle.model}`].filter(Boolean).join(' · '))}</option>`).join('')}</select></label>
      <label class="field">Service name<input name="serviceType" maxlength="120" value="${h(filters.serviceType)}" placeholder="Oil, tires, battery…"></label>
      <button class="secondary" type="submit" ${state?.loading ? 'disabled' : ''}>${state?.loading ? 'Searching…' : 'Search history'}</button>
    </form>
    ${state ? entries.length ? `<div class="list" aria-live="polite">${entries.map(service => `<div class="domain-row">
      <div class="row"><strong>${h(service.serviceType)}</strong><span>${h(service.performedOn)}</span></div>
      <p class="item-detail">${h(service.vehicleName)} · ${Number(service.odometer).toLocaleString()} mi · $${cents(service.costCents)}</p>
      ${service.dueOn ? `<p class="item-detail">Next date ${h(service.dueOn)}</p>` : ''}${service.dueOdometer != null ? `<p class="item-detail">Next at ${Number(service.dueOdometer).toLocaleString()} mi</p>` : ''}
      ${service.notes ? `<p class="item-detail">${h(service.notes)}</p>` : ''}
    </div>`).join('')}</div>` : '<p class="empty" aria-live="polite">No service records match these filters.</p>' : '<p class="empty">Choose filters and search service records.</p>'}
    ${state?.nextCursor ? `<button class="secondary" data-vehicle-history-more="${h(state.nextCursor)}" ${state.loading ? 'disabled' : ''}>Load older records</button>` : ''}
  </section>`;
}

export function vehiclesView(data, adult, historySearch = null) {
  const vehicles = data?.vehicles || [];
  const services = data?.services || [];
  const records = id => services.filter(item => item.vehicleId === id);
  return `<header class="greeting"><div><div class="eyebrow">Keep every trip ready</div><h1>Vehicles</h1><div class="subtle">Local service, odometer and registration history.</div></div>${adult ? '<button class="primary" data-property-open="vehicle">Add vehicle</button>' : ''}</header>
    <div class="list">${vehicles.length ? vehicles.map(vehicle => `<article class="card domain-row"><div class="row"><strong class="item-title">${h([vehicle.nickname, `${vehicle.year} ${vehicle.make} ${vehicle.model}`].filter(Boolean).join(' · '))}</strong><span class="badge">${h(fuels[vehicle.fuel] || vehicle.fuel)}</span></div><p class="item-detail">${vehicle.odometer.toLocaleString()} miles${vehicle.registrationDue ? ` · Registration due ${h(vehicle.registrationDue)}` : ''}${vehicle.vin ? ` · VIN ${h(vehicle.vin)}` : ''}</p>${vehicle.notes ? `<p class="item-detail">${h(vehicle.notes)}</p>` : ''}${adult ? `<div class="actions"><button class="text-button" data-vehicle-edit="${h(vehicle.id)}">Edit vehicle</button><button class="primary" data-service-new="${h(vehicle.id)}">Record service</button><button class="secondary" data-service-new="${h(vehicle.id)}" data-service-kind="tire">Tire maintenance</button><button class="secondary" data-service-new="${h(vehicle.id)}" data-service-kind="battery">Battery maintenance</button></div>` : ''}${records(vehicle.id).length ? `<details class="domain-details"><summary>Service history (${records(vehicle.id).length})</summary><div class="list">${records(vehicle.id).map(service => `<div class="domain-row"><div class="row"><strong>${h(service.serviceType)}</strong><span>${h(service.performedOn)}</span></div><p class="item-detail">${service.odometer.toLocaleString()} mi · $${cents(service.costCents)}${service.dueOn ? ` · Next ${h(service.dueOn)}` : ''}${service.dueOdometer != null ? ` · at ${service.dueOdometer.toLocaleString()} mi` : ''}</p>${service.notes ? `<p class="item-detail">${h(service.notes)}</p>` : ''}</div>`).join('')}</div></details>` : '<p class="empty">No service history yet.</p>'}</article>`).join('') : '<p class="empty">No vehicles added.</p>'}</div>
    ${adult ? vehicleHistorySearchView(historySearch, vehicles) : ''}`;
}

export function vehicleForm(vehicle) {
  return `<header class="greeting"><h1>${vehicle?.id ? 'Edit vehicle' : 'New vehicle'}</h1></header><form class="card form form-card" id="vehicle-form" data-record-id="${h(vehicle?.id)}" data-version="${h(vehicle?.version)}">
    <label class="field">Make<input name="make" maxlength="80" value="${h(vehicle?.make)}" required></label><label class="field">Model<input name="model" maxlength="100" value="${h(vehicle?.model)}" required></label><label class="field">Year<input type="number" name="year" min="1886" max="2200" value="${h(vehicle?.year || new Date().getFullYear())}" required></label>
    <label class="field">Fuel type<select name="fuel">${Object.entries(fuels).map(([key,label]) => `<option value="${key}" ${vehicle?.fuel === key ? 'selected' : ''}>${label}</option>`).join('')}</select></label><label class="field">Nickname<input name="nickname" maxlength="80" value="${h(vehicle?.nickname)}"></label><label class="field">VIN (optional)<input name="vin" maxlength="17" minlength="17" value="${h(vehicle?.vin)}"></label>
    <label class="field">Current odometer (miles)<input type="number" name="odometer" min="0" max="2000000" value="${h(vehicle?.odometer || 0)}" required></label><label class="field">Registration due<input type="date" name="registrationDue" value="${h(vehicle?.registrationDue)}"></label><label class="field">Notes<textarea name="notes" maxlength="2000">${h(vehicle?.notes)}</textarea></label>
    <div class="actions"><button class="primary">Save vehicle</button><button type="button" class="secondary" data-nav="vehicles">Cancel</button></div></form>`;
}

export function vehicleServiceForm(vehicle, service, kind = '') {
  const preset = vehicleServicePresets[kind];
  return `<header class="greeting"><h1>${preset?.title || 'Record vehicle service'}</h1><p class="subtle">${h(`${vehicle.year} ${vehicle.make} ${vehicle.model}`)}</p>${preset ? `<p class="subtle">${preset.guidance}</p>` : ''}</header><form class="card form form-card" id="vehicle-service-form" data-vehicle-id="${h(vehicle.id)}">
    <label class="field">Service type<input name="serviceType" maxlength="120" value="${h(service?.serviceType || preset?.serviceType)}" placeholder="Oil change, tires, battery…" required></label><label class="field">Date performed<input type="date" name="performedOn" value="${h(service?.performedOn || new Date().toISOString().slice(0,10))}" required></label><label class="field">Odometer (miles)<input type="number" name="odometer" min="0" max="2000000" value="${h(vehicle.odometer)}" required></label>
    <label class="field">Next due date<input type="date" name="dueOn" value="${h(service?.dueOn)}"></label><label class="field">Next due odometer<input type="number" name="dueOdometer" min="0" max="2000000" value="${h(service?.dueOdometer)}"></label><label class="field">Repeat every (months)<input type="number" name="intervalMonths" min="1" max="120" value="${h(service?.intervalMonths)}"></label><label class="field">Repeat every (miles)<input type="number" name="intervalMiles" min="1" max="500000" value="${h(service?.intervalMiles)}"></label>
    <label class="field">Cost ($)<input name="cost" inputmode="decimal" pattern="[0-9]+(\\.[0-9]{1,2})?" value="${cents(service?.costCents)}"></label><label class="field">Notes<textarea name="notes" maxlength="2000">${h(service?.notes)}</textarea></label>
    <div class="actions"><button class="primary">Save service</button><button type="button" class="secondary" data-nav="vehicles">Cancel</button></div></form>`;
}
