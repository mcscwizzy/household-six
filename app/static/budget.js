import { escapeHtml as h } from './html.js';

const currency = new Intl.NumberFormat(undefined, { style: 'currency', currency: 'USD' });
const dollars = cents => currency.format((Number(cents) || 0) / 100);
const amount = cents => `${Math.trunc(cents / 100)}.${String(Math.abs(cents) % 100).padStart(2, '0')}`;

function monthSelect(data) {
  return `<label class="field budget-month">Month<input id="budget-month" type="month" value="${h(data?.month || '')}"></label>`;
}

function offsetMonth(value, offset) {
  const [year, month] = (value || '').split('-').map(Number);
  if (!year || !month) return '';
  const date = new Date(year, month - 1 + offset, 1);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`;
}

function customRangeReport(data) {
  const current = data?.month || '';
  const report = data?.rangeReport;
  const startMonth = report?.startMonth || offsetMonth(current, -11);
  const endMonth = report?.endMonth || current;
  const query = new URLSearchParams({ startMonth, endMonth });
  return `<section class="card budget-range-report" aria-labelledby="budget-range-title">
    <h2 id="budget-range-title">Custom date range</h2>
    <p class="item-detail">Compare recorded income, paid bills and expenses by month. Select 1–60 whole months; amounts use exact cents and unpaid planned bills are excluded.</p>
    <form class="form form-grid budget-form" id="budget-range-report-form">
      <label class="field">From month<input type="month" name="startMonth" value="${h(startMonth)}" required></label>
      <label class="field">Through month<input type="month" name="endMonth" value="${h(endMonth)}" required></label>
      <button class="primary">Show comparison</button>
    </form>
    ${report ? `<a class="secondary button-link" href="/api/budget/export?${query}">Export this range as CSV</a>
      <div class="budget-range-table" tabindex="0" aria-label="Budget month comparison">
        <table><thead><tr><th scope="col">Month</th><th scope="col">Income</th><th scope="col">Bills paid</th><th scope="col">Expenses</th><th scope="col">Surplus / deficit</th></tr></thead>
        <tbody>${report.periods.map(period => `<tr><th scope="row">${h(period.month)}</th><td>${dollars(period.incomeCents)}</td><td>${dollars(period.paidBillCents)}</td><td>${dollars(period.expenseCents)}</td><td>${dollars(period.surplusCents)}</td></tr>`).join('')}
        <tr class="budget-range-total"><th scope="row">Total</th><td>${dollars(report.totals.incomeCents)}</td><td>${dollars(report.totals.paidBillCents)}</td><td>${dollars(report.totals.expenseCents)}</td><td>${dollars(report.totals.surplusCents)}</td></tr></tbody></table>
      </div>
      <h3>Expense categories</h3>
      ${report.categories.length ? `<ul class="budget-range-categories">${report.categories.map(category => `<li><span>${h(category.category)}</span><strong>${dollars(category.expenseCents)}</strong></li>`).join('')}</ul>` : '<p class="empty">No expenses were recorded in this range.</p>'}` : ''}
  </section>`;
}

function panel(title, content, id) {
  return `<details class="card domain-details" data-panel="budget-${id}"><summary>${h(title)}</summary><div class="list">${content}</div></details>`;
}

function archiveSearchView(state) {
  const filters = state?.filters || {};
  const result = state?.result;
  const entries = result?.entries || [];
  return `<section class="card budget-archive-search" aria-labelledby="budget-archive-search-title">
    <h2 id="budget-archive-search-title">Search all archived records</h2>
    <p class="item-detail">Search income and expenses across months. Leave the date range blank to search all archived records.</p>
    <form class="form form-grid budget-form" id="budget-archive-search-form">
      <label class="field">Text<input name="query" maxlength="120" value="${h(filters.query || '')}" placeholder="Source, description or category"></label>
      <label class="field">Record type<select name="kind"><option value="all" ${!filters.kind || filters.kind === 'all' ? 'selected' : ''}>Income and expenses</option><option value="income" ${filters.kind === 'income' ? 'selected' : ''}>Income</option><option value="expense" ${filters.kind === 'expense' ? 'selected' : ''}>Expenses</option></select></label>
      <label class="field">From month<input type="month" name="startMonth" value="${h(filters.startMonth || '')}"></label>
      <label class="field">Through month<input type="month" name="endMonth" value="${h(filters.endMonth || '')}"></label>
      <div class="actions"><button class="primary">Search archive</button>${state?.hasSearched ? '<button class="secondary" type="button" data-budget-archive-clear>Clear search</button>' : ''}</div>
    </form>
    ${state?.loading ? '<p class="item-detail" role="status">Searching archived records…</p>' : ''}
    ${state?.error ? `<p class="notice error" role="alert">${h(state.error)}</p>` : ''}
    ${state?.hasSearched && !state.loading ? entries.length ? `<div class="list" aria-label="Archived budget search results">${entries.map(entry => {
      const income = entry.kind === 'income';
      const detail = income ? entry.month : `${entry.category} · ${entry.date}`;
      const restore = income
        ? `<button class="secondary" type="button" data-budget-income-restore="${h(entry.id)}" data-version="${entry.version}">Restore income</button>`
        : `<button class="secondary" type="button" data-budget-expense-restore="${h(entry.id)}" data-version="${entry.version}">Restore expense</button>`;
      return `<article class="card domain-row budget-ledger-row"><div class="actions"><div><strong>${h(entry.label)} · ${income ? 'income' : 'expense'}</strong><div class="item-detail">${h(detail)}</div></div><span class="badge">${dollars(entry.amountCents)}</span></div>${restore}</article>`;
    }).join('')}</div>${result.hasMore ? `<button class="secondary" type="button" data-budget-archive-more ${state.loadingMore ? 'disabled' : ''}>${state.loadingMore ? 'Loading…' : 'Load more archived records'}</button>` : ''}` : '<p class="empty">No archived records match those filters.</p>' : ''}
  </section>`;
}

export function budgetView(data) {
  const summary = data?.summary || {};
  const incomeForm = `<form class="form form-card budget-form" id="budget-income-form">
    <h3>Record monthly income</h3>
    <input type="hidden" name="month" value="${h(data?.month || '')}">
    <label class="field">Source<input name="source" maxlength="100" required></label>
    <label class="field">Amount in USD<input name="amount" type="number" inputmode="decimal" min="0.01" max="9999999.99" step="0.01" required></label>
    <button class="primary">Add income</button></form>`;
  const billForm = `<form class="form form-card budget-form" id="budget-bill-form">
    <h3>Add recurring bill or obligation</h3>
    <label class="field">Name<input name="title" maxlength="100" required></label>
    <label class="field">Category<input name="category" maxlength="60" required placeholder="Utilities"></label>
    <label class="field">Amount in USD<input name="amount" type="number" inputmode="decimal" min="0.01" max="9999999.99" step="0.01" required></label>
    <label class="field">Next due<input name="dueOn" type="date" required></label>
    <label class="field">Repeats<select name="frequency"><option value="monthly">Monthly</option><option value="yearly">Yearly</option><option value="once">One time</option></select></label>
    <button class="primary">Save bill</button></form>`;
  const expenseForm = `<form class="form form-card budget-form" id="budget-expense-form">
    <h3>Record an expense</h3><label class="field">Date<input name="date" type="date" required></label>
    <label class="field">Category<input name="category" maxlength="60" required placeholder="Food"></label>
    <label class="field">Description<input name="description" maxlength="180" required></label>
    <label class="field">Amount in USD<input name="amount" type="number" inputmode="decimal" min="0.01" max="9999999.99" step="0.01" required></label>
    <button class="primary">Add expense</button></form>`;
  const targetForm = `<form class="form form-card budget-form" id="budget-target-form">
    <h3>Set a monthly target</h3><input type="hidden" name="month" value="${h(data?.month || '')}">
    <label class="field">Category<input name="category" maxlength="60" required></label>
    <label class="field">Target in USD<input name="amount" type="number" inputmode="decimal" min="0.01" max="9999999.99" step="0.01" required></label>
    <button class="primary">Save target</button></form>`;
  const goalForm = `<form class="form form-card budget-form" id="budget-goal-form">
    <h3>Create a savings goal</h3><label class="field">Goal<input name="title" maxlength="100" required></label>
    <label class="field">Target in USD<input name="targetAmount" type="number" inputmode="decimal" min="0.01" max="9999999.99" step="0.01" required></label>
    <label class="field">Target date<input name="targetDate" type="date"></label>
    <label class="field">Notes<textarea name="notes" maxlength="500"></textarea></label>
    <button class="primary">Save goal</button></form>`;
  return `<header class="greeting"><div><div class="eyebrow">Private household finances</div><h1>Budget</h1>
    <p class="subtle">Manual records only. Allowance remains separate.</p></div>
    <a class="secondary button-link" href="/api/budget/export?month=${encodeURIComponent(data?.month || '')}">Export month as CSV</a></header>
    <div class="budget-period">${monthSelect(data)}</div>
    <section class="budget-summary" aria-label="Monthly summary">
      <article class="card"><span class="item-detail">Income</span><strong>${dollars(summary.incomeCents)}</strong></article>
      <article class="card"><span class="item-detail">Planned bills</span><strong>${dollars(summary.billCents)}</strong></article>
      <article class="card"><span class="item-detail">Expenses</span><strong>${dollars(summary.expenseCents)}</strong></article>
      <article class="card"><span class="item-detail">Surplus / deficit</span><strong>${dollars(summary.surplusCents)}</strong></article>
    </section>
    ${panel('Monthly income', `${incomeForm}${data?.income?.length ? data.income.map(entry => `<article class="card domain-row budget-ledger-row">
      <div class="actions"><strong>${h(entry.source)}</strong><span class="badge">${dollars(entry.amountCents)}</span></div>
      <div class="actions"><button class="secondary danger" type="button" data-budget-income-archive="${h(entry.id)}">Archive</button></div>
      <details data-panel="budget-edit-income-${h(entry.id)}"><summary>Edit income</summary><form class="form budget-form" data-budget-income-edit="${h(entry.id)}">
        <input type="hidden" name="expectedVersion" value="${entry.version}">
        <label class="field">Month<input name="month" type="month" value="${h(entry.month)}" required></label>
        <label class="field">Source<input name="source" maxlength="100" value="${h(entry.source)}" required></label>
        <label class="field">Amount in USD<input name="amount" type="number" inputmode="decimal" min="0.01" max="9999999.99" step="0.01" value="${amount(entry.amountCents)}" required></label>
        <button class="secondary">Save income</button></form></details>
    </article>`).join('') : '<p class="empty">No income recorded for this month.</p>'}`, 'income')}
    ${panel('Archived budget records', `<p class="item-detail">Archived records for ${h(data?.month || 'this month')}. Restoring keeps the original amount and date and returns it to summaries.</p>
      ${data?.archivedIncome?.length ? data.archivedIncome.map(entry => `<article class="card domain-row budget-ledger-row">
        <div class="actions"><strong>${h(entry.source)} · income</strong><span class="badge">${dollars(entry.amountCents)}</span></div>
        <div class="item-detail">${h(entry.month)}</div>
        <button class="secondary" type="button" data-budget-income-restore="${h(entry.id)}" data-version="${entry.version}">Restore income</button>
      </article>`).join('') : ''}
      ${data?.archivedExpenses?.length ? data.archivedExpenses.map(entry => `<article class="card domain-row budget-ledger-row">
        <div class="actions"><div><strong>${h(entry.description)} · expense</strong><div class="item-detail">${h(entry.category)} · ${h(entry.date)}</div></div><span class="badge">${dollars(entry.amountCents)}</span></div>
        <button class="secondary" type="button" data-budget-expense-restore="${h(entry.id)}" data-version="${entry.version}">Restore expense</button>
      </article>`).join('') : ''}
      ${data?.archivedIncome?.length || data?.archivedExpenses?.length ? '' : '<p class="empty">No archived income or expenses for this month.</p>'}`, 'archived')}
    ${panel('Bills and upcoming obligations', `${billForm}${data?.bills?.length ? data.bills.map(bill => `<article class="card domain-row">
      <div class="actions"><strong>${h(bill.title)}</strong><span class="badge">${dollars(bill.amountCents)} · ${h(bill.frequency)}</span></div>
      <p class="item-detail">${h(bill.category)} · Due ${h(bill.dueOn)}</p>
      <div class="actions"><button class="secondary" data-budget-bill-pay="${h(bill.id)}">Record payment</button>
      <button class="secondary danger" data-budget-bill-archive="${h(bill.id)}">Archive</button></div>
      <details data-panel="budget-edit-bill-${h(bill.id)}"><summary>Edit bill</summary><form class="form budget-form" data-budget-bill-edit="${h(bill.id)}">
        <input type="hidden" name="expectedVersion" value="${bill.version}">
        <label class="field">Name<input name="title" maxlength="100" value="${h(bill.title)}" required></label>
        <label class="field">Category<input name="category" maxlength="60" value="${h(bill.category)}" required></label>
        <label class="field">Amount in USD<input name="amount" type="number" min="0.01" step="0.01" value="${amount(bill.amountCents)}" required></label>
        <label class="field">Next due<input name="dueOn" type="date" value="${h(bill.dueOn)}" required></label>
        <label class="field">Repeats<select name="frequency">${[['monthly','Monthly'],['yearly','Yearly'],['once','One time']].map(([value,label])=>`<option value="${value}" ${value===bill.frequency?'selected':''}>${label}</option>`).join('')}</select></label>
        <button class="secondary">Save bill</button></form></details>
    </article>`).join('') : '<p class="empty">No active bills or obligations.</p>'}
    ${data?.upcoming?.length ? `<p class="item-detail">Due in the next 30 days: ${h(data.upcoming.map(bill => `${bill.title} · ${bill.dueOn}`).join(' · '))}</p>` : ''}`, 'bills')}
    ${panel('Expenses', `${expenseForm}${data?.expenses?.length ? data.expenses.map(entry => `<article class="card domain-row budget-ledger-row">
      <div class="actions"><div><strong>${h(entry.description)}</strong><div class="item-detail">${h(entry.category)} · ${h(entry.date)}</div></div><span class="badge">${dollars(entry.amountCents)}</span></div>
      <div class="actions"><button class="secondary danger" type="button" data-budget-expense-archive="${h(entry.id)}">Archive</button></div>
      <details data-panel="budget-edit-expense-${h(entry.id)}"><summary>Edit expense</summary><form class="form budget-form" data-budget-expense-edit="${h(entry.id)}">
        <input type="hidden" name="expectedVersion" value="${entry.version}">
        <label class="field">Date<input name="date" type="date" value="${h(entry.date)}" required></label>
        <label class="field">Category<input name="category" maxlength="60" value="${h(entry.category)}" required></label>
        <label class="field">Description<input name="description" maxlength="180" value="${h(entry.description)}" required></label>
        <label class="field">Amount in USD<input name="amount" type="number" inputmode="decimal" min="0.01" max="9999999.99" step="0.01" value="${amount(entry.amountCents)}" required></label>
        <button class="secondary">Save expense</button></form></details>
    </article>`).join('') : '<p class="empty">No expenses for this month.</p>'}`, 'expenses')}
    ${panel('Spending by category', `${data?.categorySummaries?.length ? data.categorySummaries.map(item => `<article class="card row dashboard-shopping">
      <div><strong>${h(item.category)}</strong><div class="item-detail">Spent ${dollars(item.expenseCents)}${item.targetCents === null ? '' : ` · Target ${dollars(item.targetCents)}`}</div></div>
      ${item.remainingCents === null ? '' : `<strong>${dollars(item.remainingCents)} remaining</strong>`}</article>`).join('') : '<p class="empty">Category summaries appear when you add expenses or monthly targets.</p>'}`, 'category-summary')}
    ${panel('Category targets', `${targetForm}${data?.targets?.length ? data.targets.map(target => `<article class="card domain-row"><div class="row dashboard-shopping"><div><strong>${h(target.category)}</strong><div class="item-detail">Target for ${h(target.month)}</div></div><strong>${dollars(target.amountCents)}</strong></div>
      <form class="actions budget-form" data-budget-target-edit="${h(target.id)}"><input type="hidden" name="expectedVersion" value="${target.version}">
        <label class="field">Update target<input name="amount" type="number" inputmode="decimal" min="0.01" max="9999999.99" step="0.01" value="${amount(target.amountCents)}" required></label><button class="secondary">Save target</button>
        <button class="secondary danger" type="button" data-budget-target-archive="${h(target.id)}">Archive</button></form></article>`).join('') : '<p class="empty">No monthly targets set.</p>'}`, 'targets')}
    ${panel('Savings goals', `${goalForm}${data?.goals?.length ? data.goals.map(goal => `<article class="card domain-row"><div class="actions"><strong>${h(goal.title)}</strong><span class="badge">${dollars(goal.savedCents)} / ${dollars(goal.targetCents)}</span></div>
      <progress max="${goal.targetCents}" value="${Math.min(goal.savedCents, goal.targetCents)}" aria-label="Progress for ${h(goal.title)}"></progress>
      ${goal.targetDate ? `<p class="item-detail">Target date ${h(goal.targetDate)}</p>` : ''}
      <form class="actions budget-form" data-budget-goal-edit="${h(goal.id)}"><input type="hidden" name="expectedVersion" value="${goal.version}">
        <label class="field">Goal<input name="title" maxlength="100" value="${h(goal.title)}" required></label>
        <label class="field">Target in USD<input name="targetAmount" type="number" min="0.01" step="0.01" value="${amount(goal.targetCents)}" required></label>
        <label class="field">Target date<input name="targetDate" type="date" value="${h(goal.targetDate || '')}"></label>
        <label class="field">Notes<textarea name="notes" maxlength="500">${h(goal.notes)}</textarea></label><button class="secondary">Save goal</button>
        <button class="secondary danger" type="button" data-budget-goal-archive="${h(goal.id)}">Archive</button></form>
      <form class="actions budget-form" data-budget-deposit="${h(goal.id)}"><input type="hidden" name="expectedVersion" value="${goal.version}">
        <label class="field">Add savings<input name="amount" type="number" inputmode="decimal" min="0.01" max="9999999.99" step="0.01" required></label><button class="secondary">Record deposit</button></form></article>`).join('') : '<p class="empty">No savings goals yet.</p>'}`, 'goals')}
    ${panel('12-month cash flow comparison', `<div class="budget-history">${(data?.history || []).map(month => `<article class="card"><strong>${h(month.month)}</strong>
      <div class="item-detail">Income ${dollars(month.incomeCents)} · Bills paid ${dollars(month.paidBillCents)} · Expenses ${dollars(month.expenseCents)}</div>
      <div class="item-detail">Recorded surplus / deficit ${dollars(month.surplusCents)}</div></article>`).join('')}</div>`, 'history')}
    ${panel('12-month category trends', `${data?.categoryTrends?.length ? `<p class="item-detail">Top 24 categories by recorded expense total.</p>${data.categoryTrends.map(trend => `<article class="card budget-trend-card">
      <div class="actions"><strong>${h(trend.category)}</strong><span class="badge">12-month total ${dollars(trend.totalCents)}</span></div>
      <div class="budget-trend-periods">${trend.periods.map(period => `<div class="budget-trend-period"><span>${h(period.month)}</span><strong>${dollars(period.expenseCents)}</strong></div>`).join('')}</div>
    </article>`).join('')}` : '<p class="empty">Category trends appear after you record expenses.</p>'}`, 'category-trends')}
    ${customRangeReport(data)}
    ${archiveSearchView(data?.archiveSearch)}`;
}
