import assert from 'node:assert/strict';
import { inventoryView } from '../app/static/inventory.js';

const data = { items: [], history: [] };
const search = {
  filters: { dateFrom: '2026-12-01', dateTo: '2026-12-02', item: 'rice', location: 'pantry', direction: 'use' },
  entries: [{ id: 'move-1', title: 'Brown rice', location: 'pantry', direction: 'use', amount: '1', unit: 'bag',
    created_at: '2026-12-02 09:00:00' }],
  nextCursor: '2026-12-01:123e4567-e89b-42d3-a456-123456789012',
};

const adult = inventoryView(data, '', true, search);
assert.match(adult, /Search stock history/);
assert.match(adult, /name="dateFrom"/);
assert.match(adult, /name="dateTo"/);
assert.match(adult, /name="item"[^>]*value="rice"/);
assert.match(adult, /name="location"/);
assert.match(adult, /name="direction"/);
assert.match(adult, /Brown rice/);
assert.match(adult, /data-inventory-history-more=/);

const child = inventoryView(data, '', false, search);
assert.doesNotMatch(child, /inventory-history-search-form/);
assert.doesNotMatch(child, /data-inventory-history-more=/);

console.log('Inventory movement history search view passed.');
