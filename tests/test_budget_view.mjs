import assert from 'node:assert/strict';
import { budgetView } from '../app/static/budget.js';

const view = budgetView({
  month: '2026-11',
  income: [{ id: 'income-one', month: '2026-11', source: 'Paycheck', amountCents: 125005, version: 3, active: true }],
  archivedIncome: [{ id: 'income-old', month: '2026-11', source: 'Old paycheck', amountCents: 5000, version: 4, active: false }],
  expenses: [{ id: 'expense-one', date: '2026-11-10', category: 'Food', description: 'Groceries',
    amountCents: 1599, version: 2, active: true }],
  archivedExpenses: [{ id: 'expense-old', date: '2026-11-08', category: 'Food', description: 'Old groceries',
    amountCents: 2500, version: 5, active: false }],
  archiveSearch: { hasSearched: true, filters: { query: 'market', kind: 'expense',
    startMonth: '2025-12', endMonth: '2026-11' }, result: { entries: [{ id: 'older-expense',
      kind: 'expense', date: '2026-01-04', month: '2026-01', label: 'Farmers market',
      category: 'Food', amountCents: 500, version: 7 }], nextCursor: 'opaque-cursor', hasMore: true } },
});

assert.match(view, /data-budget-income-edit="income-one"/, 'income entries can be edited');
assert.match(view, /data-budget-income-archive="income-one"/, 'income entries can be reversibly archived');
assert.match(view, /name="expectedVersion" value="3"/, 'income edits carry their expected version');
assert.match(view, /data-budget-expense-edit="expense-one"/, 'expense entries can be edited');
assert.match(view, /data-budget-expense-archive="expense-one"/, 'expense entries can be reversibly archived');
assert.match(view, /data-budget-income-restore="income-old" data-version="4"/, 'archived income has a versioned restore action');
assert.match(view, /data-budget-expense-restore="expense-old" data-version="5"/, 'archived expenses have a versioned restore action');
assert.match(view, /Archived budget records/, 'the selected-month archive is available');
assert.match(view, /budget-archive-search-form/, 'adults can search all archived months');
assert.match(view, /value="market"/, 'archive search retains its term across renders');
assert.match(view, /data-budget-expense-restore="older-expense" data-version="7"/,
  'global archive search results can be restored with the current expected version');
assert.match(view, /data-budget-archive-more/, 'archive search exposes bounded pagination');
assert.match(view, /name="expectedVersion" value="2"/, 'expense edits carry their expected version');
assert.match(view, /value="1250\.05"/, 'the income form renders exact cents as a decimal amount');
assert.match(view, /value="15\.99"/, 'the expense form renders exact cents as a decimal amount');
