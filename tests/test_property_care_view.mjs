import assert from 'node:assert/strict';
import { maintenanceView, vehicleServiceForm, vehiclesView } from '../app/static/property-care.js';

const vehicle = { id: 'vehicle-1', make: 'Toyota', model: 'Prius', year: 2022, nickname: 'Blue car', odometer: 28000 };
const data = { vehicles: [vehicle], services: [] };
const adultView = vehiclesView(data, true);
const childView = vehiclesView(data, false);

assert.match(adultView, /data-service-new="vehicle-1" data-service-kind="tire"[^>]*>Tire maintenance/,
  'adults have a dedicated tire maintenance action');
assert.match(adultView, /data-service-new="vehicle-1" data-service-kind="battery"[^>]*>Battery maintenance/,
  'adults have a dedicated battery maintenance action');
assert.doesNotMatch(childView, /data-service-kind=/, 'child and display views do not render adult service actions');

const tireForm = vehicleServiceForm(vehicle, null, 'tire');
assert.match(tireForm, /<h1>Record tire maintenance<\/h1>/, 'the tire action opens a clearly named form');
assert.match(tireForm, /name="serviceType"[^>]*value="Tire rotation"/, 'tire maintenance starts with an editable service label');
assert.match(tireForm, /name="intervalMiles"[^>]*value=""/, 'tire interval stays blank for user or manufacturer guidance');

const batteryForm = vehicleServiceForm(vehicle, null, 'battery');
assert.match(batteryForm, /<h1>Record battery maintenance<\/h1>/, 'the battery action opens a clearly named form');
assert.match(batteryForm, /name="serviceType"[^>]*value="Battery inspection"/, 'battery maintenance starts with an editable service label');
assert.match(batteryForm, /name="intervalMonths"[^>]*value=""/, 'battery interval stays blank for user guidance');

const maintenanceHistory = {
  filters: { dateFrom: '2026-01-01', dateTo: '2026-12-02', category: 'hvac', asset: 'Upstairs' },
  entries: [{ id: 'maint-1', assetTitle: 'Upstairs HVAC', category: 'hvac', performedOn: '2026-12-01',
    costCents: 2495, notes: 'Changed the filter', performedByName: 'Adult' }],
  nextCursor: '2026-11-01:123e4567-e89b-42d3-a456-123456789012', loading: false,
};
const vehicleHistory = {
  filters: { dateFrom: '2026-01-01', dateTo: '2026-12-02', vehicle: 'vehicle-1', serviceType: 'tire' },
  entries: [{ id: 'service-1', vehicleId: 'vehicle-1', vehicleName: 'Blue car', serviceType: 'Tire rotation',
    performedOn: '2026-11-30', odometer: 28000, costCents: 7500, notes: 'Rotation' }],
  nextCursor: '2026-10-01:123e4567-e89b-42d3-a456-123456789012', loading: false,
};

const maintenance = maintenanceView({ schedules: [], history: [], templates: [] }, [], true, maintenanceHistory);
assert.match(maintenance, /Search maintenance history/);
assert.match(maintenance, /name="category"/);
assert.match(maintenance, /name="asset"[^>]*value="Upstairs"/);
assert.match(maintenance, /Upstairs HVAC/);
assert.match(maintenance, /\$24\.95/);
assert.match(maintenance, /data-maintenance-history-more=/);

const vehicleSearch = vehiclesView(data, true, vehicleHistory);
assert.match(vehicleSearch, /Search vehicle service history/);
assert.match(vehicleSearch, /name="vehicle"/);
assert.match(vehicleSearch, /name="serviceType"[^>]*value="tire"/);
assert.match(vehicleSearch, /Tire rotation/);
assert.match(vehicleSearch, /Blue car/);
assert.match(vehicleSearch, /data-vehicle-history-more=/);
assert.doesNotMatch(maintenanceView({ schedules: [], history: [], templates: [] }, [], false, maintenanceHistory),
  /maintenance-history-search-form/);
assert.doesNotMatch(vehiclesView(data, false, vehicleHistory), /vehicle-history-search-form/);

console.log('Property-care history and quick maintenance controls passed.');
