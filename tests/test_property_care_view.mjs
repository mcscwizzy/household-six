import assert from 'node:assert/strict';
import { vehicleServiceForm, vehiclesView } from '../app/static/property-care.js';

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

console.log('Vehicle tire and battery maintenance controls passed.');
