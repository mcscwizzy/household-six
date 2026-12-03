import assert from 'node:assert/strict';
import { budgetView } from '../app/static/budget.js';

const view = budgetView({
  month: '2026-11',
  income: [{ id: 'income-one', month: '2026-11', source: 'Paycheck', amountCents: 125005, version: 3, active: true }],
  expenses: [{ id: 'expense-one', date: '2026-11-10', category: 'Food', description: 'Groceries',
    amountCents: 1599, version: 2, active: true }],
});

assert.match(view, /data-budget-income-edit="income-one"/, 'income entries can be edited');
assert.match(view, /data-budget-income-archive="income-one"/, 'income entries can be reversibly archived');
assert.match(view, /name="expectedVersion" value="3"/, 'income edits carry their expected version');
assert.match(view, /data-budget-expense-edit="expense-one"/, 'expense entries can be edited');
assert.match(view, /data-budget-expense-archive="expense-one"/, 'expense entries can be reversibly archived');
assert.match(view, /name="expectedVersion" value="2"/, 'expense edits carry their expected version');
assert.match(view, /value="1250\.05"/, 'the income form renders exact cents as a decimal amount');
assert.match(view, /value="15\.99"/, 'the expense form renders exact cents as a decimal amount');
