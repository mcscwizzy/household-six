import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { deflateSync } from 'node:zlib';
import { chromium, webkit } from 'playwright';

const baseURL = process.env.HOUSEHOLD_SIX_URL || 'http://127.0.0.1:3000';
const artifactDir = process.env.PLAYWRIGHT_OUTPUT_DIR || 'artifacts/e2e';
const username = `browser-${Date.now()}`;
const password = `Browser-${crypto.randomUUID()}-Test-Password`;
const screenshots = [];

function jpegDimensions(base64) {
  const bytes = Buffer.from(base64, 'base64');
  for (let offset = 2; offset + 9 < bytes.length;) {
    if (bytes[offset] !== 0xff) { offset++; continue; }
    const marker = bytes[offset + 1];
    if ([0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf].includes(marker)) {
      return { width: bytes.readUInt16BE(offset + 7), height: bytes.readUInt16BE(offset + 5) };
    }
    if (marker === 0xd8 || marker === 0xd9 || (marker >= 0xd0 && marker <= 0xd7)) { offset += 2; continue; }
    const length = bytes.readUInt16BE(offset + 2);
    if (length < 2) return null;
    offset += length + 2;
  }
  return null;
}

function pngChunk(name, content) {
  const type = Buffer.from(name, 'ascii');
  const input = Buffer.concat([type, content]);
  let crc = 0xffffffff;
  for (const byte of input) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ (0xedb88320 & -(crc & 1));
  }
  const length = Buffer.alloc(4);
  length.writeUInt32BE(content.length);
  const checksum = Buffer.alloc(4);
  checksum.writeUInt32BE((crc ^ 0xffffffff) >>> 0);
  return Buffer.concat([length, type, content, checksum]);
}

function householdPreviewPng() {
  const width = 240;
  const height = 120;
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header[8] = 8;
  header[9] = 6;
  const scanlines = Buffer.alloc(height * (1 + width * 4));
  for (let y = 0; y < height; y++) {
    const row = y * (1 + width * 4);
    scanlines[row] = 0;
    for (let x = 0; x < width; x++) {
      const offset = row + 1 + x * 4;
      const color = x < width / 2 ? [35, 60, 50] : [120, 147, 125];
      scanlines.set([...color, 255], offset);
    }
  }
  return Buffer.concat([
    Buffer.from('89504e470d0a1a0a', 'hex'),
    pngChunk('IHDR', header),
    pngChunk('IDAT', deflateSync(scanlines)),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);
}

function householdPreviewPdf() {
  const stream = 'BT /F1 16 Tf 20 55 Td (Household Six PDF preview) Tj ET\n';
  const objects = [
    '1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n',
    '2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n',
    '3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 240 120] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n',
    `4 0 obj\n<< /Length ${Buffer.byteLength(stream, 'ascii')} >>\nstream\n${stream}endstream\nendobj\n`,
    '5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n',
  ];
  const parts = [Buffer.from('%PDF-1.4\n', 'ascii')];
  const offsets = [0];
  for (const object of objects) {
    offsets.push(Buffer.concat(parts).length);
    parts.push(Buffer.from(object, 'ascii'));
  }
  const xrefOffset = Buffer.concat(parts).length;
  parts.push(Buffer.from(`xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${offsets.slice(1)
    .map(offset => `${String(offset).padStart(10, '0')} 00000 n \n`).join('')}\n`, 'ascii'));
  parts.push(Buffer.from(`trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`, 'ascii'));
  return Buffer.concat(parts);
}

async function captureOfflineScreen(page, engine, name) {
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} offline ${name} view overflows at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  const filename = `${engine.name()}-offline-${name}.png`;
  await page.screenshot({ path: `${artifactDir}/${filename}`, fullPage: true });
  screenshots.push(filename);
}

async function addShoppingItem(page, title, engine) {
  // These items are fixtures for the offline queue state machine. The shopping form
  // is exercised earlier; direct authenticated creation avoids coupling queue setup
  // to background SSE refresh timing after an offline/re-authentication cycle.
  const identityResponse = await page.request.get(`${baseURL}/api/me`);
  assert.equal(identityResponse.status(), 200, `${engine.name()} queue fixture requires an authenticated session`);
  const identity = await identityResponse.json();
  const listId = await page.locator('#shopping-list').inputValue();
  const response = await page.request.post(
    `${baseURL}/api/shopping/lists/${encodeURIComponent(listId)}/items`,
    { data: { csrf: identity.csrf, mutationId: crypto.randomUUID(), title, quantity: '1', category: 'Queue test' } },
  );
  assert.equal(response.status(), 201, `${engine.name()} shopping item should be created for queue coverage`);
  const created = await response.json();
  const completeButton = page.getByRole('button', { name: `Complete ${title}` });
  await completeButton.waitFor();
  assert.equal(await completeButton.getAttribute('data-complete'), created.id,
    `${engine.name()} rendered queue fixture should match the authenticated creation receipt`);
  return created.id;
}

async function selectShoppingList(page, label) {
  const select = page.locator('#shopping-list');
  const option = select.getByRole('option', { name: label });
  const listId = await option.getAttribute('value');
  const refreshed = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.pathname === '/api/shopping' && url.searchParams.get('list') === listId
      && response.request().method() === 'GET';
  });
  await select.selectOption(listId);
  assert.equal((await refreshed).status(), 200, 'selected shopping list should finish loading before form input');
}

async function waitForSixJob(page, id, timeoutMs = 300_000) {
  const deadline = Date.now() + timeoutMs;
  let job;
  while (Date.now() < deadline) {
    const response = await page.request.get(`${baseURL}/api/six`);
    assert.equal(response.status(), 200, 'Six job status should remain available while processing');
    const { jobs } = await response.json();
    job = jobs.find(item => item.id === id);
    assert.ok(job, 'the queued Six job should remain visible to its owner');
    if (!['queued', 'running'].includes(job.state)) return job;
    await page.waitForTimeout(500);
  }
  assert.fail(`Six job should leave the single-worker queue within ${timeoutMs}ms; last state: ${job?.state || 'missing'}`);
}

async function initializeHousehold() {
  const response = await fetch(`${baseURL}/api/setup`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ household: 'Browser Test Home', displayName: 'Browser Owner', username, password }),
  });
  assert.equal(response.status, 200, 'first-run setup should create disposable household');
}

await initializeHousehold();
await mkdir(artifactDir, { recursive: true });

const engines = process.env.HOUSEHOLD_SIX_BROWSER === 'chromium' ? [chromium]
  : process.env.HOUSEHOLD_SIX_BROWSER === 'webkit' ? [webkit] : [chromium, webkit];
for (const engine of engines) {
  const browser = await engine.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: 'allow' });
  const page = await context.newPage();
  page.on('pageerror', err => console.error(engine.name(), err.message));
  await page.goto(baseURL);
  await page.locator('#auth-form').getByLabel('Username').fill(username);
  await page.locator('#auth-form').getByLabel('Password').fill(password);
  const ownerLoginResponse = page.waitForResponse(response => response.url().endsWith('/api/login'));
  await page.getByRole('button', { name: 'Sign in' }).click();
  assert.equal((await ownerLoginResponse).status(), 200, `${engine.name()} owner login should succeed`);
  try {
    await page.locator('.shell').waitFor();
  } catch (error) {
    const authError = await page.locator('.notice.error').textContent().catch(() => '');
    console.error(engine.name(), 'login succeeded but app shell did not render', authError || '(no auth message)');
    throw error;
  }
  const initialQueueIdentity = await page.request.get(`${baseURL}/api/me`).then(response => response.json());
  const initialQueue = await page.evaluate(async identity => {
    const offline = await import('/offline.js');
    return offline.queuedFor(identity.householdId, identity.id);
  }, { householdId: initialQueueIdentity.user.householdId, id: initialQueueIdentity.user.id });
  assert.deepEqual(initialQueue, [], `${engine.name()} a fresh scoped queue opens as an empty IndexedDB store`);

  await page.getByRole('button', { name: /Add/ }).first().click();
  await page.getByRole('button', { name: 'Task', exact: true }).click();
  const taskTitle = `Browser chore ${engine.name()} ${Date.now()}`;
  await page.getByLabel('Title').fill(taskTitle);
  await page.getByRole('button', { name: 'Save task' }).click();
  await page.getByText(taskTitle).waitFor();
  await page.getByRole('button', { name: `Complete ${taskTitle}` }).click();
  await page.getByRole('button', { name: `Completed ${taskTitle}` }).waitFor();

  await page.locator('button[data-nav=more]:visible').click();
  const sixMembersLoaded = page.waitForResponse(response => new URL(response.url()).pathname === '/api/members');
  const sixJobsLoaded = page.waitForResponse(response => new URL(response.url()).pathname === '/api/six');
  await page.getByRole('button', { name: 'Six' }).click();
  await Promise.all([sixMembersLoaded, sixJobsLoaded]);
  await page.getByRole('heading', { name: 'Six' }).waitFor();
  assert.equal(await page.locator('#six-recipe-import-help').isVisible(), false,
    `${engine.name()} recipe import help should stay hidden for the default action`);
  const initialSixData = await page.request.get(`${baseURL}/api/six`).then(response => response.json());
  if (initialSixData.modelEnabled) {
    let attachedPayload;
    const captureAttachmentPost = request => {
      if (request.url().endsWith('/api/six') && request.method() === 'POST') attachedPayload = request.postDataJSON();
    };
    page.on('request', captureAttachmentPost);
    await page.locator('#six-form select[name=kind]').selectOption('recipe');
    assert.equal(await page.locator('#six-recipe-import-help').isVisible(), true,
      `${engine.name()} recipe import help should appear only after selecting Recipe extraction`);
    await page.locator('#six-form select[name=kind]').selectOption('grocery');
    assert.equal(await page.locator('#six-recipe-import-help').isVisible(), false,
      `${engine.name()} recipe import help should hide when Recipe extraction is not selected`);
    await page.locator('#six-form select[name=kind]').selectOption('recipe');
    await page.locator('#six-form textarea[name=text]').fill('Read this recipe card.');
    await page.locator('#six-form input[name=attachment]').setInputFiles('tests/fixtures/six/recipe-card-photo.png');
    const attachmentResponse = page.waitForResponse(response => response.url().endsWith('/api/six')
      && response.request().method() === 'POST');
    await page.locator('#six-form').getByRole('button', { name: 'Send to Six' }).click();
    const attachmentEnqueue = await attachmentResponse;
    assert.equal(attachmentEnqueue.status(), 202, `${engine.name()} resized image should reach Six`);
    const attachmentJob = await attachmentEnqueue.json();
    page.off('request', captureAttachmentPost);
    await page.getByText('Request queued.').waitFor();
    assert.equal(attachedPayload?.fileType, 'image/jpeg', `${engine.name()} assistant images should be normalized to JPEG`);
    const resizedDimensions = jpegDimensions(attachedPayload?.attachment || '');
    assert.ok(resizedDimensions && Math.max(resizedDimensions.width, resizedDimensions.height) <= 640,
      `${engine.name()} assistant image should be capped at 640 pixels on its longest edge`);
    const completedAttachmentJob = await waitForSixJob(page, attachmentJob.id);
    assert.ok(['proposal', 'result', 'clarification', 'failed'].includes(completedAttachmentJob.state),
      `${engine.name()} image job should reach a terminal state before the next request uses the single worker`);
    await page.locator('#six-form textarea[name=text]').fill('');
    await page.locator('#six-form input[name=attachment]').setInputFiles([]);

    const maintenanceRequest = page.waitForResponse(response => response.url().endsWith('/api/six')
      && response.request().method() === 'POST');
    await page.locator('#six-form select[name=kind]').selectOption('maintenance');
    await page.locator('#six-form textarea[name=text]').fill(
      'Schedule a maintenance reminder: Replace HVAC filter due 2035-03-10 every 3 months.');
    await page.locator('#six-form').getByRole('button', { name: 'Send to Six' }).click();
    const enqueue = await maintenanceRequest;
    assert.equal(enqueue.status(), 202, `${engine.name()} Six should queue a maintenance proposal`);
    const queuedJob = await enqueue.json();
    let maintenanceJob;
    for (let attempt = 0; attempt < 80; attempt++) {
      const jobs = await page.request.get(`${baseURL}/api/six`).then(response => response.json());
      maintenanceJob = jobs.jobs.find(job => job.id === queuedJob.id);
      if (maintenanceJob?.state === 'proposal' || maintenanceJob?.state === 'clarification') break;
      await page.waitForTimeout(100);
    }
    assert.equal(maintenanceJob?.state, 'proposal', `${engine.name()} deterministic maintenance should be reviewable`);
    await page.locator('[data-six-refresh]').click();
    await page.locator(`details[data-panel="six-edit-${maintenanceJob.id}"] summary`).click();
    const editForm = page.locator(`form[data-six-edit="${maintenanceJob.id}"]`);
    await editForm.waitFor();
    await editForm.locator('input[name=maintenanceTitle]').fill(`HVAC filter review ${engine.name()}`);
    await editForm.locator('input[name=maintenanceDueOn]').fill('2035-03-11');
    await editForm.getByRole('button', { name: 'Save proposal edits' }).click();
    await page.getByText('Proposal edits saved.').waitFor();
    const editedCard = page.locator('article.domain-row').filter({ hasText: `HVAC filter review ${engine.name()}` }).last();
    await editedCard.getByRole('button', { name: 'Apply proposal' }).click();
    await page.getByText('Proposal reviewed.').waitFor();
    const persistedMaintenance = await page.request.get(`${baseURL}/api/maintenance`).then(response => response.json());
    assert.ok(persistedMaintenance.schedules.some(schedule => schedule.title === `HVAC filter review ${engine.name()}`
      && schedule.dueOn === '2035-03-11' && schedule.frequency === 'monthly' && schedule.intervalCount === 3),
    `${engine.name()} edited proposal should require confirmation and persist its exact schedule`);
    await page.screenshot({ path: `${artifactDir}/${engine.name()}-six-maintenance-proposal.png`, fullPage: true });
    screenshots.push(`${engine.name()}-six-maintenance-proposal.png`);

    const importedRecipeTitle = `Pasted skillet ${engine.name()}`;
    const recipeSource = JSON.stringify({
      '@context': 'https://schema.org', '@type': 'Recipe', name: 'Skillet beans', recipeYield: '2',
      recipeIngredient: ['1/2 cup beans', '1 tablespoon oil'],
      recipeInstructions: [{ '@type': 'HowToStep', text: 'Warm the oil.' },
        { '@type': 'HowToStep', text: 'Add the beans and heat through.' }],
    });
    const recipeRequest = page.waitForResponse(response => response.url().endsWith('/api/six')
      && response.request().method() === 'POST');
    await page.locator('#six-form select[name=kind]').selectOption('recipe');
    await page.locator('#six-form textarea[name=text]').fill(recipeSource);
    await page.locator('#six-form').getByRole('button', { name: 'Send to Six' }).click();
    const recipeEnqueue = await recipeRequest;
    assert.equal(recipeEnqueue.status(), 202, `${engine.name()} recipe import should queue for review`);
    const recipeQueued = await recipeEnqueue.json();
    let recipeJob;
    for (let attempt = 0; attempt < 80; attempt++) {
      const jobs = await page.request.get(`${baseURL}/api/six`).then(response => response.json());
      recipeJob = jobs.jobs.find(job => job.id === recipeQueued.id);
      if (recipeJob?.state === 'proposal' || recipeJob?.state === 'failed') break;
      await page.waitForTimeout(100);
    }
    assert.equal(recipeJob?.state, 'proposal', `${engine.name()} JSON-LD import should become an editable proposal`);
    assert.equal(recipeJob.result.data.title, 'Skillet beans', `${engine.name()} recipe title should parse deterministically`);
    assert.equal((await page.request.get(`${baseURL}/api/recipes`).then(response => response.json())).recipes
      .some(recipe => recipe.title === 'Skillet beans'), false,
    `${engine.name()} imported recipe must not save before confirmation`);
    await page.locator('[data-six-refresh]').click();
    await page.locator(`details[data-panel="six-edit-${recipeJob.id}"] summary`).click();
    const recipeEdit = page.locator(`form[data-six-edit="${recipeJob.id}"]`);
    await recipeEdit.locator('input[name=recipeTitle]').fill(importedRecipeTitle);
    await recipeEdit.locator('input[name=recipeServings]').fill('4');
    const recipeUpdate = page.waitForResponse(response => response.url().endsWith(`/api/six/${recipeJob.id}/proposal`)
      && response.request().method() === 'POST');
    await recipeEdit.getByRole('button', { name: 'Save proposal edits' }).click();
    assert.equal((await recipeUpdate).status(), 200, `${engine.name()} recipe edit should persist as a pending proposal`);
    await page.getByText('Proposal edits saved.').waitFor();
    const importedCard = page.locator('article.domain-row').filter({ hasText: importedRecipeTitle }).last();
    const recipeDecision = page.waitForResponse(response => response.url().endsWith(`/api/six/${recipeJob.id}/decision`)
      && response.request().method() === 'POST');
    await importedCard.getByRole('button', { name: 'Apply proposal' }).click();
    assert.equal((await recipeDecision).status(), 200, `${engine.name()} edited recipe should require explicit approval`);
    await page.getByText('Proposal reviewed.').waitFor();
    const savedRecipes = await page.request.get(`${baseURL}/api/recipes`).then(response => response.json());
    assert.ok(savedRecipes.recipes.some(recipe => recipe.title === importedRecipeTitle && recipe.servings === 4),
      `${engine.name()} imported recipe should save the edited version only after approval`);
  }
  await page.evaluate(async () => {
    const { sixView } = await import('/six.js');
    const example = document.createElement('div');
    example.innerHTML = sixView({ modelEnabled: false, jobs: [{
      id: 'browser-edit-proposal', kind: 'grocery', state: 'proposal', version: 1,
      result: { kind: 'grocery', data: { items: [{ title: 'Oats', quantity: '2 bags', category: '' }] } },
    }] });
    document.querySelector('main.main').replaceChildren(example);
  });
  await page.locator('details.six-proposal-editor summary').last().click();
  const editInput = page.locator('form[data-six-edit] input[name="itemTitle_0"]');
  await editInput.fill('Oats for pancakes');
  await page.evaluate(() => document.activeElement?.blur());
  await page.locator('form[data-six-edit]').screenshot({ path: `${artifactDir}/${engine.name()}-six-proposal-edit.png` });
  screenshots.push(`${engine.name()}-six-proposal-edit.png`);
  const sixRefresh = page.waitForResponse(response => new URL(response.url()).pathname === '/api/six');
  const session = await page.request.get(`${baseURL}/api/me`).then(response => response.json());
  const revisionEvent = await page.request.post(`${baseURL}/api/calendar`, { data: {
    csrf: session.csrf, mutationId: crypto.randomUUID(), title: `Proposal refresh ${engine.name()}`,
    start: '2035-04-06T18:00', end: '2035-04-06T19:00', timezone: 'America/Chicago',
  } });
  assert.equal(revisionEvent.status(), 201);
  await sixRefresh;
  assert.equal(await editInput.inputValue(), 'Oats for pancakes',
    `${engine.name()} real-time refresh should preserve unsaved Six proposal edits`);
  await page.locator('button[data-nav=tasks]:visible').click();
  await page.getByRole('heading', { name: 'Chore board' }).waitFor();

  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    const dimensions = await page.evaluate(() => ({
      viewport: document.documentElement.clientWidth,
      content: document.documentElement.scrollWidth,
    }));
    assert.ok(dimensions.content <= dimensions.viewport, `${engine.name()} horizontal overflow at ${width}px: ${JSON.stringify(dimensions)}`);
  }

  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-light.png`, fullPage: true });
  screenshots.push(`${engine.name()}-light.png`);
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-dark.png`, fullPage: true });
  screenshots.push(`${engine.name()}-dark.png`);

  await page.emulateMedia({ colorScheme: 'light' });
  await page.locator('button[data-nav=calendar]:visible').click();
  const calendarName = `School ${engine.name()}`;
  await page.getByText('Add calendar', { exact: true }).click();
  await page.getByLabel('Calendar name').fill(calendarName);
  await page.getByRole('button', { name: 'Create calendar' }).click();
  await page.locator('#calendar-collection').selectOption({ label: calendarName });
  const subscriptionStatus = await page.request.get(`${baseURL}/api/calendar/subscriptions`);
  if (subscriptionStatus.status() === 200) {
    const subscriptionOptions = await subscriptionStatus.json();
    let feedName = null;
    await page.evaluate(() => {
      const originalFetch = window.fetch.bind(window);
      window.__providerOriginalFetch = originalFetch;
      window.__providerCreatePayload = null;
      window.fetch = async (input, init = {}) => {
        const url = new URL(typeof input === 'string' ? input : input.url, location.href);
        const method = String(init.method || 'GET').toUpperCase();
        if (url.pathname === '/api/calendar/subscriptions' && method === 'GET') {
          const response = await originalFetch(input, init);
          const data = await response.json();
          return new Response(JSON.stringify({ ...data, googleEnabled: true, microsoftEnabled: true,
            providers: [{ id: 'browser-provider-google', provider: 'google' }] }), {
            status: 200, headers: { 'Content-Type': 'application/json' },
          });
        }
        if (url.pathname === '/api/calendar/providers/google/calendars' && method === 'GET') {
          return new Response(JSON.stringify({ calendars: [
            { id: 'school-calendar', name: 'School calendar' },
            { id: 'unsafe-<calendar>', name: '<img src=x onerror=alert(1)>' },
          ] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
        }
        if (url.pathname === '/api/calendar/subscriptions' && method === 'POST') {
          window.__providerCreatePayload = JSON.parse(init.body || '{}');
          return new Response(JSON.stringify({ id: 'browser-provider-subscription', status: 'pending' }), {
            status: 201, headers: { 'Content-Type': 'application/json' },
          });
        }
        return originalFetch(input, init);
      };
    });
    await page.locator('button[data-nav=tasks]:visible').click();
    await page.getByRole('heading', { name: 'Chore board' }).waitFor();
    await page.locator('button[data-nav=calendar]:visible').click();
    await page.getByRole('button', { name: 'Load calendars' }).waitFor();
    const providerSource = page.locator('#calendar-subscription-form [name=sourceType]');
    await providerSource.selectOption('google');
    await page.getByLabel('Public feed or CalDAV server URL').waitFor({ state: 'hidden' });
    assert.equal(await page.getByLabel('Public feed or CalDAV server URL').getAttribute('required'), null,
      `${engine.name()} OAuth provider sources do not require a public URL`);
    await page.getByRole('button', { name: 'Load calendars' }).click();
    await page.locator('[data-provider-calendar-select] option[value="school-calendar"]').waitFor({ state: 'attached' });
    const unsafeOption = page.locator('[data-provider-calendar-select] option[value="unsafe-<calendar>"]');
    assert.equal(await unsafeOption.textContent(), '<img src=x onerror=alert(1)>',
      `${engine.name()} provider calendar names are inserted as text`);
    await page.locator('[data-provider-calendar-select]').selectOption('school-calendar');
    await page.getByLabel('Feed name').fill(`Google school ${engine.name()}`);
    await page.getByLabel('Add events to').selectOption({ label: calendarName });
    await page.getByRole('button', { name: 'Add calendar source' }).click();
    await page.getByText('Read-only calendar source added.').waitFor();
    const providerPayload = await page.evaluate(() => window.__providerCreatePayload);
    assert.deepEqual(providerPayload, {
      sourceType: 'google', name: `Google school ${engine.name()}`, calendarId: await page.locator('#calendar-collection').inputValue(),
      providerAccountId: 'browser-provider-google', externalCalendarId: 'school-calendar',
      csrf: providerPayload.csrf, mutationId: providerPayload.mutationId,
    }, `${engine.name()} provider source creation sends only scoped provider/calendar identifiers`);
    assert.ok(!('url' in providerPayload) && !('username' in providerPayload) && !('appPassword' in providerPayload),
      `${engine.name()} provider source creation must not send arbitrary addresses or credentials`);
    await page.evaluate(() => { window.fetch = window.__providerOriginalFetch; });
    if (subscriptionOptions.caldavEnabled) {
      const appPassword = `CalDAV-${crypto.randomUUID()}-Private`;
      await page.evaluate(engineName => {
        const originalFetch = window.fetch.bind(window);
        window.__householdDiscoveryOriginalFetch = originalFetch;
        window.fetch = async (input, init = {}) => {
          const url = typeof input === 'string' ? input : input.url;
          if (new URL(url, location.href).pathname === '/api/calendar/subscriptions/discover') {
            window.__householdDiscoveryRequest = JSON.parse(init.body || '{}');
            return new Response(JSON.stringify({ calendars: [{
              name: `Family & school ${engineName}`,
              url: `https://calendar.example/${engineName}/family/`,
            }] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
          }
          return originalFetch(input, init);
        };
      }, engine.name());
      await page.locator('#calendar-subscription-form [name=sourceType]').selectOption('caldav');
      await page.getByLabel('Public feed or CalDAV server URL').fill('https://calendar.example/dav/');
      await page.getByLabel('Account name').fill(`family-${engine.name()}@example.test`);
      await page.getByLabel('App-specific password').fill(appPassword);
      await page.getByRole('button', { name: 'Find calendars on this server' }).click();
      await page.getByText(/Found 1 event calendars/).waitFor();
      const discoveryRequest = await page.evaluate(() => window.__householdDiscoveryRequest);
      assert.equal(discoveryRequest?.appPassword, appPassword,
        `${engine.name()} discovery should send the password only in its explicit request`);
      await page.getByLabel('Discovered event calendar').selectOption({ label: `Family & school ${engine.name()}` });
      assert.equal(await page.getByLabel('Public feed or CalDAV server URL').inputValue(),
        `https://calendar.example/${engine.name()}/family/`);
      assert.ok(!(await page.locator('body').innerText()).includes(appPassword),
        `${engine.name()} discovery must not render the password`);
      await page.evaluate(() => { window.fetch = window.__householdDiscoveryOriginalFetch; });
      if (subscriptionOptions.caldavBidirectionalEnabled) {
        const writePassword = `CalDAV-write-${crypto.randomUUID()}-Private`;
        await page.locator('#calendar-subscription-form [name=sourceType]').selectOption('caldav');
        await page.getByLabel('Feed name').fill(`Writable CalDAV ${engine.name()}`);
        await page.getByLabel('Public feed or CalDAV server URL').fill('https://calendar.example/dav/writable/');
        await page.getByLabel('Account name').fill(`write-${engine.name()}@example.test`);
        await page.getByLabel('App-specific password').fill(writePassword);
        await page.getByLabel('Synchronization').selectOption('bidirectional');
        await page.getByLabel('Add events to').selectOption({ label: calendarName });
        await page.evaluate(() => {
          const originalFetch = window.fetch.bind(window);
          window.__writebackOriginalFetch = originalFetch;
          window.__writebackPayload = null;
          window.fetch = async (input, init = {}) => {
            const url = new URL(typeof input === 'string' ? input : input.url, location.href);
            const method = String(init.method || 'GET').toUpperCase();
            if (url.pathname === '/api/calendar/subscriptions' && method === 'POST') {
              window.__writebackPayload = JSON.parse(init.body || '{}');
              return new Response(JSON.stringify({ id: 'mock-bidirectional-subscription',
                syncMode: 'bidirectional', sourceType: 'caldav', status: 'pending' }), {
                status: 201, headers: { 'Content-Type': 'application/json' },
              });
            }
            return originalFetch(input, init);
          };
        });
        await page.getByRole('button', { name: 'Add calendar source' }).click();
        await page.getByText(/Bidirectional CalDAV source added/).waitFor();
        const writebackPayload = await page.evaluate(() => window.__writebackPayload);
        assert.equal(writebackPayload?.syncMode, 'bidirectional',
          `${engine.name()} writable CalDAV choice is sent explicitly`);
        assert.equal(writebackPayload?.appPassword, writePassword,
          `${engine.name()} app password is sent only in the explicit create request`);
        assert.ok(!(await page.locator('body').innerText()).includes(writePassword),
          `${engine.name()} writeback credentials never appear in rendered content`);
        await page.evaluate(() => { window.fetch = window.__writebackOriginalFetch; });
      }
    }
    if (subscriptionOptions.icsEnabled) {
      feedName = `Read-only school feed ${engine.name()}`;
      const secretUrl = `https://calendar.example/${engine.name()}.ics?secret=do-not-render-${engine.name()}`;
      await page.locator('#calendar-subscription-form [name=sourceType]').selectOption('ics');
      await page.getByLabel('Feed name').fill(feedName);
      await page.getByLabel('Public feed or CalDAV server URL').fill(secretUrl);
      await page.getByLabel('Add events to').selectOption({ label: calendarName });
      await page.getByRole('button', { name: 'Add calendar source' }).click();
      await page.getByText(feedName, { exact: true }).waitFor();
      assert.ok(!(await page.locator('body').innerText()).includes('do-not-render'),
        `${engine.name()} saved feed URL must not be displayed`);
    }
    await page.locator('.calendar-subscriptions').screenshot({
      path: `${artifactDir}/${engine.name()}-calendar-subscriptions.png`,
    });
    screenshots.push(`${engine.name()}-calendar-subscriptions.png`);
    for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        `${engine.name()} subscription panel overflow at ${width}px`);
    }
    await page.setViewportSize({ width: 390, height: 844 });
    if (feedName) {
      page.once('dialog', dialog => dialog.accept());
      await page.getByRole('button', { name: 'Remove source' }).click();
      await page.getByText(feedName, { exact: true }).waitFor({ state: 'detached' });
    }
  } else {
    assert.equal(subscriptionStatus.status(), 404, 'disabled feed management stays hidden');
    assert.equal(await page.locator('#calendar-subscription-form').count(), 0);
  }
  await page.getByRole('button', { name: 'New event' }).click();
  const eventTitle = `Library visit ${engine.name()}`;
  await page.getByLabel('Event title').fill(eventTitle);
  await page.getByLabel('Category').selectOption('school');
  await page.getByLabel('Calendar').selectOption({ label: calendarName });
  await page.getByLabel('Repeat').selectOption('weekly');
  await page.getByRole('button', { name: 'Save event' }).click();
  await page.getByRole('button', { name: eventTitle, exact: true }).first().waitFor();
  await page.getByRole('button', { name: 'agenda', exact: true }).click();
  await page.locator('.calendar-event-category').filter({ hasText: 'School' }).first().waitFor();
  await page.locator('.calendar-event-calendar').filter({ hasText: calendarName }).first().waitFor();
  await page.locator('#calendar-collection').selectOption({ label: calendarName });
  await page.getByRole('button', { name: new RegExp(eventTitle) }).first().waitFor();
  await page.getByRole('button', { name: 'month', exact: true }).click();
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} calendar overflow at ${width}px`);
    if (width >= 760) {
      assert.ok(await page.evaluate(() => {
        const main = document.querySelector('.main');
        return main && main.getBoundingClientRect().top >= 64 && main.getBoundingClientRect().top <= 120;
      }), `${engine.name()} desktop content should start below the top bar at ${width}px`);
    }
  }
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-calendar-desktop.png`, fullPage: true });
  screenshots.push(`${engine.name()}-calendar-desktop.png`);
  await page.setViewportSize({ width: 390, height: 844 });
  for (const view of ['week', 'day', 'agenda']) {
    const button = page.getByRole('button', { name: view, exact: true });
    await button.click();
    await page.getByRole('button', { name: view, exact: true, pressed: true }).waitFor();
  }
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-agenda.png`, fullPage: true });
  screenshots.push(`${engine.name()}-agenda.png`);
  const firstOccurrence = page.getByRole('button', { name: new RegExp(eventTitle) }).first();
  const seriesStartDate = await firstOccurrence.getAttribute('data-calendar-occurrence');
  const laterOccurrence = page.getByRole('button', { name: new RegExp(eventTitle) }).nth(1);
  const selectedOccurrenceDate = await laterOccurrence.getAttribute('data-calendar-occurrence');
  await laterOccurrence.click();
  assert.equal((await page.getByLabel('Start').inputValue()).slice(0, 10), selectedOccurrenceDate,
    `${engine.name()} occurrence editor should use the selected instance date`);
  await page.getByLabel('Apply changes to').selectOption('series');
  assert.equal((await page.getByLabel('Start').inputValue()).slice(0, 10), seriesStartDate,
    `${engine.name()} series editor should use the first series date`);
  await page.getByLabel('Apply changes to').selectOption('future');
  assert.equal((await page.getByLabel('Start').inputValue()).slice(0, 10), selectedOccurrenceDate,
    `${engine.name()} future editor should use the selected instance date`);
  await page.getByLabel('Apply changes to').selectOption('occurrence');
  const overrideTitle = `${eventTitle} rescheduled`;
  await page.getByLabel('Event title').fill(overrideTitle);
  await page.getByRole('button', { name: 'Save event' }).click();
  await page.getByRole('button', { name: new RegExp(overrideTitle) }).first().waitFor();
  await page.getByText('Calendar updated.').waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.getByRole('button', { name: /Shopping lists/ }).click();
  await page.getByText('New list', { exact: true }).click();
  const listName = `Weekend market ${engine.name()}`;
  await page.getByLabel('List name').fill(listName);
  await page.getByRole('button', { name: 'Create list' }).click();
  await page.waitForFunction(name => document.querySelector('#shopping-list')?.selectedOptions[0]?.textContent === name, listName);
  await page.getByLabel('Item name').fill('Rolled oats');
  await page.getByLabel('Quantity').fill('2 bags');
  await page.getByLabel('Category').fill('Pantry');
  await page.getByRole('button', { name: 'Add to list' }).click();
  await page.getByRole('button', { name: 'Edit Rolled oats' }).click();
  await page.getByLabel('Quantity').fill('3 bags');
  await page.getByRole('button', { name: 'Save item' }).click();
  await page.getByText('3 bags').waitFor();
  await page.getByRole('button', { name: 'Shopping mode', exact: true }).click();
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    const fits = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    assert.ok(fits, `${engine.name()} shopping mode overflow at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-shopping.png`, fullPage: true });
  screenshots.push(`${engine.name()}-shopping.png`);
  const memberPassword = `Child-${crypto.randomUUID()}-Test-Password`;
  const memberUsername = `child-${engine.name()}-${Date.now()}`;
  const ownerSession = await (await page.request.get(`${baseURL}/api/me`)).json();
  const member = await page.request.post(`${baseURL}/api/members`, { data: {
    csrf: ownerSession.csrf, displayName: `Child ${engine.name()}`, role: 'child',
    username: memberUsername, password: memberPassword,
  } });
  assert.equal(member.status(), 201);
  const memberRecord = await member.json();
  const childName = `Child ${engine.name()}`;
  const displayUsername = `display-${engine.name()}-${Date.now()}`;
  const displayPassword = `Display-${crypto.randomUUID()}-Test-Password`;
  const displayMember = await page.request.post(`${baseURL}/api/members`, { data: {
    csrf: ownerSession.csrf, displayName: `Wall ${engine.name()}`, role: 'display',
    username: displayUsername, password: displayPassword,
  } });
  assert.equal(displayMember.status(), 201);
  const memberResetPassword = `Reset-${crypto.randomUUID()}-Safe-Passphrase`;
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=members]:visible').click();
  await page.getByRole('heading', { name: 'Members' }).waitFor();
  const memberCard = page.locator('article.card').filter({ hasText: childName }).last();
  await memberCard.getByText('Edit profile', { exact: true }).click();
  const profileForm = memberCard.locator('form[data-profile-id]');
  await profileForm.locator('select[name=color]').selectOption('#54768C');
  await profileForm.locator('select[name=avatar]').selectOption('fox');
  await profileForm.getByRole('button', { name: 'Save profile' }).click();
  await page.getByText('Profile saved.').waitFor();
  assert.equal((await page.request.get(`${baseURL}/api/members`).then(r => r.json()))
    .members.find(record => record.id === memberRecord.id).avatar_key, 'fox');

  page.once('dialog', dialog => dialog.accept());
  await memberCard.getByRole('button', { name: 'Disable account' }).click();
  await memberCard.getByText('Disabled', { exact: true }).waitFor();
  const disabledContext = await browser.newContext();
  const disabledLogin = await disabledContext.request.post(`${baseURL}/api/login`, {
    data: { username: memberUsername, password: memberPassword },
  });
  assert.equal(disabledLogin.status(), 401, 'disabled members cannot start a session');
  await disabledContext.close();
  await memberCard.getByRole('button', { name: 'Reactivate account' }).click();
  await page.getByText('Account reactivated.').waitFor();
  await memberCard.locator('details').nth(1).locator('summary').click();
  await memberCard.locator('form[data-member-reset] input[name=newPassword]').waitFor({ state: 'visible' });
  await memberCard.locator('form[data-member-reset]').locator('input[name=newPassword]').fill(memberResetPassword);
  await memberCard.locator('form[data-member-reset]').getByRole('button', { name: /Reset password/ }).click();
  await page.getByText('Password reset. Active sessions were revoked.').waitFor();
  const oldPasswordContext = await browser.newContext();
  const oldPasswordLogin = await oldPasswordContext.request.post(`${baseURL}/api/login`, {
    data: { username: memberUsername, password: memberPassword },
  });
  assert.equal(oldPasswordLogin.status(), 401, 'password reset rejects the old password');
  await oldPasswordContext.close();

  const childSessionContext = await browser.newContext();
  const childLogin = await childSessionContext.request.post(`${baseURL}/api/login`, {
    data: { username: memberUsername, password: memberResetPassword },
  });
  assert.equal(childLogin.status(), 200);
  const childSession = (await childSessionContext.request.get(`${baseURL}/api/sessions`).then(r => r.json())).sessions[0];
  assert.equal(childSession.current, true);
  const childSettingsPage = await childSessionContext.newPage();
  await childSettingsPage.goto(baseURL);
  await childSettingsPage.locator('.shell').waitFor();
  await childSettingsPage.locator('button[data-nav=more]:visible').click();
  await childSettingsPage.getByRole('heading', { name: 'More', exact: true }).waitFor();
  await childSettingsPage.locator('button[data-nav=settings]:visible').click();
  await childSettingsPage.locator('#password-form').waitFor();
  await childSettingsPage.getByText('This device', { exact: false }).waitFor();
  await memberCard.locator('details').nth(2).locator('summary').click();
  await memberCard.getByRole('button', { name: 'Load active sessions' }).click();
  await memberCard.getByText('Household device', { exact: true }).waitFor();
  const revokeResponse = page.waitForResponse(response => response.url().endsWith('/api/sessions/revoke'));
  page.once('dialog', dialog => dialog.accept());
  await memberCard.locator(`button[data-session-revoke="${childSession.id}"]`).click();
  assert.equal((await revokeResponse).status(), 200, 'an owner can revoke a same-household member session');
  assert.equal((await childSessionContext.request.get(`${baseURL}/api/me`).then(r => r.json())).user, null,
    'revoked sessions stop authenticating immediately');
  await childSessionContext.close();

  const secondOwnerContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const secondOwnerPage = await secondOwnerContext.newPage();
  await secondOwnerPage.goto(baseURL);
  await secondOwnerPage.locator('#auth-form').getByLabel('Username').fill(username);
  await secondOwnerPage.locator('#auth-form').getByLabel('Password').fill(password);
  await secondOwnerPage.getByRole('button', { name: 'Sign in' }).click();
  await secondOwnerPage.locator('.shell').waitFor();
  await secondOwnerPage.locator('button[data-nav=more]:visible').click();
  await secondOwnerPage.getByRole('heading', { name: 'More', exact: true }).waitFor();
  await secondOwnerPage.locator('button[data-nav=settings]:visible').click();
  await secondOwnerPage.getByText('This device', { exact: false }).waitFor();
  const todayPrefs = secondOwnerPage.locator('#today-preferences-form');
  await todayPrefs.getByRole('checkbox', { name: 'Upcoming events' }).uncheck();
  const choresOrder = todayPrefs.locator('[data-today-order="chores"]');
  for (let step = 0; step < 3; step++) {
    await choresOrder.getByRole('button', { name: "Move Today's chores up" }).click();
  }
  await todayPrefs.getByRole('button', { name: 'Save sections' }).click();
  await secondOwnerPage.getByText('Today dashboard sections saved.').waitFor();
  await secondOwnerPage.locator('.nav-item[data-nav=today]:visible').click();
  await secondOwnerPage.getByRole('heading', { name: 'Today’s chores', exact: true }).waitFor();
  const orderedHeadings = await secondOwnerPage.locator('.dashboard-columns > section h2').allTextContents();
  assert.equal(orderedHeadings[0], 'Today’s chores', 'Today uses the saved member section order');
  await secondOwnerPage.getByRole('heading', { name: 'Upcoming events', exact: true }).waitFor({ state: 'detached' });
  await secondOwnerPage.locator('button[data-nav=more]:visible').click();
  await secondOwnerPage.getByRole('heading', { name: 'More', exact: true }).waitFor();
  await secondOwnerPage.locator('button[data-nav=settings]:visible').click();
  await secondOwnerPage.locator('#today-preferences-form [data-restore-today]').click();
  await secondOwnerPage.getByText('Today dashboard sections saved.').waitFor();
  const restoredTodayPrefs = await secondOwnerContext.request.get(`${baseURL}/api/dashboard/preferences`);
  assert.equal(restoredTodayPrefs.status(), 200);
  assert.deepEqual((await restoredTodayPrefs.json()).sectionOrder,
    ['appointments', 'upcoming', 'meals', 'chores', 'overdue', 'unscheduled', 'maintenance', 'vehicles', 'shopping', 'rewards'],
    'restore defaults persists the original supported order');
  await secondOwnerPage.getByText('This device', { exact: false }).waitFor();
  const wallSettings = secondOwnerPage.locator('#wall-display-preferences-form');
  await wallSettings.getByLabel('Appointments').uncheck();
  await wallSettings.getByLabel('Meals').uncheck();
  await wallSettings.getByLabel('Pinned announcements').uncheck();
  await wallSettings.getByLabel('Show clock', { exact: true }).uncheck();
  const wallSave = secondOwnerPage.waitForResponse(response => response.url().endsWith('/api/dashboard/display-preferences')
    && response.request().method() === 'PUT');
  await wallSettings.getByRole('button', { name: 'Save display settings' }).click();
  assert.equal((await wallSave).status(), 200, `${engine.name()} wall display settings should persist`);
  await secondOwnerPage.getByText('Household display settings saved.').waitFor();
  await secondOwnerPage.locator('button[data-nav=more]:visible').click();
  await secondOwnerPage.locator('button[data-nav=wall]:visible').click();
  await secondOwnerPage.getByRole('heading', { name: 'Chores', exact: true }).waitFor();
  assert.equal(await secondOwnerPage.getByRole('heading', { name: 'Appointments', exact: true }).count(), 0);
  assert.equal(await secondOwnerPage.getByRole('heading', { name: 'Pinned announcements', exact: true }).count(), 0);
  assert.equal(await secondOwnerPage.locator('.wall-clock').count(), 0);
  assert.equal(await secondOwnerPage.locator('.wall-date').count(), 1);
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await secondOwnerPage.setViewportSize({ width, height: width >= 1024 ? 768 : 900 });
    const dimensions = await secondOwnerPage.evaluate(() => ({
      viewport: document.documentElement.clientWidth,
      content: document.documentElement.scrollWidth,
    }));
    assert.ok(dimensions.content <= dimensions.viewport,
      `${engine.name()} wall display overflows at ${width}px: ${JSON.stringify(dimensions)}`);
  }
  await secondOwnerPage.setViewportSize({ width: 390, height: 844 });
  await secondOwnerPage.screenshot({ path: `${artifactDir}/${engine.name()}-wall-configured.png`, fullPage: true });
  screenshots.push(`${engine.name()}-wall-configured.png`);
  await secondOwnerPage.getByRole('button', { name: 'Exit display' }).click();
  await secondOwnerPage.locator('button[data-nav=more]:visible').click();
  await secondOwnerPage.locator('button[data-nav=settings]:visible').click();
  const restoreWall = secondOwnerPage.locator('#wall-display-preferences-form');
  for (const name of ['Appointments', 'Meals', 'Pinned announcements']) {
    await restoreWall.getByLabel(name).check();
  }
  await restoreWall.getByLabel('Show clock', { exact: true }).check();
  const wallRestore = secondOwnerPage.waitForResponse(response => response.url().endsWith('/api/dashboard/display-preferences')
    && response.request().method() === 'PUT');
  await restoreWall.getByRole('button', { name: 'Save display settings' }).click();
  assert.equal((await wallRestore).status(), 200, `${engine.name()} wall display defaults should restore`);
  await secondOwnerPage.getByText('Household display settings saved.').waitFor();
  secondOwnerPage.once('dialog', dialog => dialog.accept());
  await secondOwnerPage.locator('article.card').filter({ hasText: 'This device' })
    .getByRole('button', { name: 'Revoke' }).click();
  await secondOwnerPage.locator('#auth-form').getByLabel('Username').waitFor();
  await secondOwnerContext.close();

  await page.locator('.nav-item[data-nav=tasks]:visible').click();
  await page.getByRole('button', { name: 'New chore' }).click();
  const choreName = `Pack schoolbag ${engine.name()}`;
  await page.getByLabel('Chore name').fill(choreName);
  await page.getByLabel('Repeat').selectOption('daily');
  await page.getByLabel('Routine').selectOption('morning');
  await page.getByLabel('Checklist').fill('Pack lunch\nFill water bottle');
  await page.getByLabel(`Child ${engine.name()}`, { exact: true }).check();
  await page.getByLabel('Points', { exact: true }).fill('8');
  await page.getByLabel('Require adult approval').check();
  await page.getByRole('button', { name: 'Save chore' }).click();
  await page.getByRole('heading', { name: 'Chore board' }).waitFor();
  await page.getByRole('button', { name: 'Reorder routines' }).click();
  await page.getByRole('button', { name: 'Move Morning routine later' }).click();
  await page.getByText('Routine order saved.').waitFor();
  const savedRoutineOrder = await page.locator('.chore-routine-order li strong').allTextContents();
  await page.getByLabel('Morning routine reminder time').fill('07:15');
  await page.getByLabel('Anytime chore reminder time').fill('10:30');
  await page.getByLabel('Bedtime routine reminder time').fill('20:45');
  const routineTimesSaved = page.waitForResponse(response => response.url().endsWith('/api/chores/routines/order')
    && response.request().method() === 'PUT');
  await page.getByRole('button', { name: 'Save routine reminder times' }).click();
  assert.equal((await routineTimesSaved).status(), 200, `${engine.name()} routine reminder times should save`);
  await page.getByText('Routine reminder times saved.').waitFor();
  await page.getByRole('button', { name: 'Done ordering' }).click();
  const anytimeName = `Anytime task ${engine.name()}`;
  const bedtimeName = `Bedtime task ${engine.name()}`;
  for (const [routine, title] of [['anytime', anytimeName], ['bedtime', bedtimeName]]) {
    await page.getByRole('button', { name: 'New chore' }).click();
    await page.getByLabel('Chore name').fill(title);
    await page.getByLabel('Routine').selectOption(routine);
    await page.getByRole('button', { name: 'Save chore' }).click();
    await page.getByRole('heading', { name: 'Chore board' }).waitFor();
  }
  await page.locator('.nav-item[data-nav=today]:visible').click();
  await page.locator('.dashboard-columns .chore-card .item-title').first().waitFor();
  const dashboardRoutineTitles = await page.locator('.dashboard-columns .chore-card .item-title').allTextContents();
  const titleByRoutine = { 'Anytime': anytimeName, 'Morning routine': choreName, 'Bedtime routine': bedtimeName };
  assert.deepEqual(dashboardRoutineTitles.filter(title => title.endsWith(engine.name())),
    savedRoutineOrder.map(routine => titleByRoutine[routine]), 'Today follows the saved household routine order');
  await page.locator('.nav-item[data-nav=tasks]:visible').click();
  const child = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const childPage = await child.newPage();
  const checklistTrace = [];
  let childPageErrorCount = 0;
  childPage.on('pageerror', () => childPageErrorCount++);
  childPage.on('request', request => {
    if (new URL(request.url()).pathname.endsWith('/steps/toggle')) checklistTrace.push('request');
  });
  childPage.on('requestfailed', request => {
    if (new URL(request.url()).pathname.endsWith('/steps/toggle')) checklistTrace.push('request-failed');
  });
  childPage.on('response', response => {
    if (new URL(response.url()).pathname.endsWith('/steps/toggle')) checklistTrace.push(`response-${response.status()}`);
  });
  await childPage.goto(baseURL);
  await childPage.locator('#auth-form').getByLabel('Username').fill(memberUsername);
  await childPage.locator('#auth-form').getByLabel('Password').fill(memberResetPassword);
  await childPage.getByRole('button', { name: 'Sign in' }).click();
  await childPage.locator('.shell').waitFor();
  const childChoresLoaded = childPage.waitForResponse(response => new URL(response.url()).pathname === '/api/chores'
    && response.request().method() === 'GET');
  const childTasksLoaded = childPage.waitForResponse(response => new URL(response.url()).pathname === '/api/items'
    && new URL(response.url()).searchParams.get('kind') === 'task' && response.request().method() === 'GET');
  await childPage.locator('.nav-item[data-nav=tasks]:visible').click();
  assert.equal((await childChoresLoaded).status(), 200, `${engine.name()} child chore schedules should load`);
  assert.equal((await childTasksLoaded).status(), 200, `${engine.name()} child tasks should load`);
  assert.equal(await childPage.locator('[data-chore-order-mode]').count(), 0, 'children cannot edit household routine order');
  await childPage.getByRole('heading', { name: 'Chore board' }).waitFor();
  await childPage.getByRole('button', { name: 'Complete Pack lunch' }).waitFor();
  const lunchStepResponse = childPage.waitForResponse(response =>
    /\/api\/chores\/[^/]+\/steps\/toggle$/.test(new URL(response.url()).pathname)
      && response.request().method() === 'POST');
  await childPage.getByRole('button', { name: 'Complete Pack lunch' }).click();
  try {
    assert.equal((await lunchStepResponse).status(), 200, `${engine.name()} first checklist step should save`);
  } catch (error) {
    console.error(engine.name(), 'first checklist step did not receive a successful response', {
      trace: checklistTrace, pageErrors: childPageErrorCount,
    });
    throw error;
  }
  await childPage.getByRole('button', { name: 'Complete Pack lunch' }).waitFor({ state: 'detached' });
  await childPage.getByRole('button', { name: 'Mark Pack lunch incomplete' }).waitFor();
  const bottleStepResponse = childPage.waitForResponse(response =>
    /\/api\/chores\/[^/]+\/steps\/toggle$/.test(new URL(response.url()).pathname)
      && response.request().method() === 'POST');
  await childPage.getByRole('button', { name: 'Complete Fill water bottle' }).click();
  assert.equal((await bottleStepResponse).status(), 200, `${engine.name()} second checklist step should save`);
  await childPage.getByRole('button', { name: 'Mark Fill water bottle incomplete' }).waitFor();
  await childPage.getByRole('button', { name: `Check off ${choreName}` }).waitFor();
  await childPage.getByRole('button', { name: `Check off ${choreName}` }).click();
  await childPage.getByText('Sent for approval.').waitFor();
  await page.getByRole('button', { name: `Approve chore ${choreName}` }).click();
  await page.getByText('Chore reviewed.').waitFor();
  const choreToday = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Chicago' }).format(new Date());
  const choreMemberId = (await page.request.get(`${baseURL}/api/members`).then(response => response.json()))
    .members.find(member => member.display_name === `Child ${engine.name()}`).id;
  const choreHistoryResponse = await page.request.get(`${baseURL}/api/chores/history?date_from=${choreToday}&date_to=${choreToday}&status=approved&member=${encodeURIComponent(choreMemberId)}&limit=5`);
  assert.equal(choreHistoryResponse.status(), 200, `${engine.name()} owner should query filtered completion history`);
  const choreHistoryData = await choreHistoryResponse.json();
  assert.ok(choreHistoryData.entries.some(entry => entry.title === choreName && entry.status === 'approved'),
    `${engine.name()} history endpoint should return the matching household completion`);
  await page.getByLabel('From').fill(choreToday);
  await page.getByLabel('Through').fill(choreToday);
  await page.getByLabel('Status').selectOption('approved');
  await page.getByLabel('Household member').selectOption({ label: `Child ${engine.name()}` });
  await page.getByRole('button', { name: 'Search history' }).click();
  await page.locator('.chore-history-search').getByText(choreName, { exact: true }).waitFor();
  assert.equal(await page.locator('.chore-history-search .domain-row').count(), 1,
    `${engine.name()} filtered history should show only the matching completion`);
  assert.equal(await childPage.locator('select[name="member"]').count(), 0,
    `${engine.name()} child view should not offer a cross-member history selector`);
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} populated chore history should fit at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-chores.png`, fullPage: true });
  screenshots.push(`${engine.name()}-chores.png`);

  for (const tab of [page, childPage]) {
    await tab.locator('button[data-nav=more]:visible').click();
    await tab.locator('button[data-nav=rewards]:visible').click();
  }
  await page.getByRole('button', { name: 'New reward' }).click();
  const rewardName = `Choose a movie ${engine.name()}`;
  await page.getByLabel('Reward name').fill(rewardName);
  await page.getByLabel('Point price').fill('5');
  await page.getByRole('button', { name: 'Save reward' }).click();
  await page.getByText('Reward saved.').waitFor();
  const ownerRewardRefresh = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.pathname === '/api/rewards' && response.request().method() === 'GET';
  });
  await childPage.getByRole('button', { name: `Request reward ${rewardName}` }).click();
  await childPage.getByText('Reward requested.').waitFor();
  assert.equal((await ownerRewardRefresh).status(), 200,
    `${engine.name()} owner view should refresh reward requests after the household revision changes`);
  await page.getByRole('button', { name: `Approve reward ${rewardName}` }).click();
  await childPage.getByText('Your balance · 3 points').waitFor();
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-rewards.png`, fullPage: true });
  screenshots.push(`${engine.name()}-rewards.png`);
  await child.close();

  await page.locator('.nav-item[data-nav=meals]:visible').click();
  await page.getByRole('button', { name: 'Recipes', exact: true }).click();
  await page.getByRole('button', { name: 'New recipe' }).click();
  const recipeName = `Oat breakfast ${engine.name()}`;
  await page.getByLabel('Recipe name').fill(recipeName);
  await page.getByLabel('Tags').fill('breakfast, quick');
  await page.getByLabel('Recipe servings').fill('2');
  await page.getByLabel('Ingredient', { exact: true }).fill(`Breakfast oats ${engine.name()}`);
  await page.getByLabel('Ingredient quantity').fill('1.5');
  await page.getByLabel('Unit', { exact: true }).fill('cups');
  await page.getByLabel('Shopping category').fill('Pantry');
  await page.getByLabel('Instructions').fill('Simmer and serve.');
  await page.getByRole('button', { name: 'Save recipe' }).click();
  const recipeCard = page.locator('.recipe-card').filter({ hasText: recipeName });
  await recipeCard.locator('summary').click();
  await page.getByRole('button', { name: `Add ${recipeName} to favorites` }).click();
  await page.getByText('Added to favorites.').waitFor();
  await page.getByLabel('Search recipes').fill(`Breakfast oats ${engine.name()}`);
  await page.getByRole('button', { name: `Plan this recipe` }).waitFor();
  await page.locator('#recipe-tag').selectOption('quick');
  await page.getByRole('button', { name: `Plan this recipe` }).waitFor();
  await recipeCard.getByLabel(`Ingredient units for ${recipeName}`).selectOption('metric');
  assert.equal((await recipeCard.locator('.recipe-ingredients [data-recipe-ingredient]').first().textContent()).trim(),
    '354.88 ml', `${engine.name()} metric view should convert known volume units`);
  await recipeCard.locator('[data-recipe-scale]').fill('4');
  assert.equal((await recipeCard.locator('.recipe-ingredients [data-recipe-ingredient]').first().textContent()).trim(),
    '709.76 ml', `${engine.name()} metric view should convert the scaled amount`);
  await page.locator('.nav-item[data-nav=today]:visible').click();
  await page.locator('.nav-item[data-nav=meals]:visible').click();
  await page.getByRole('button', { name: 'Recipes', exact: true }).click();
  assert.equal(await recipeCard.getByLabel(`Ingredient units for ${recipeName}`).inputValue(), 'metric',
    `${engine.name()} recipe refresh should keep the selected display unit`);
  assert.equal(await recipeCard.locator('[data-recipe-scale]').inputValue(), '4',
    `${engine.name()} recipe refresh should keep the serving scale`);
  assert.equal((await recipeCard.locator('.recipe-ingredients [data-recipe-ingredient]').first().textContent()).trim(),
    '709.76 ml', `${engine.name()} recipe refresh should restore converted, scaled ingredients`);
  await recipeCard.locator('summary').click();
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} populated recipe card should fit at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: `Start cooking ${recipeName}` }).click();
  await page.getByRole('heading', { name: 'Cooking mode' }).waitFor();
  assert.equal((await recipeCard.locator('[data-cooking-panel] [data-recipe-ingredient]').textContent()).trim(),
    '709.76 ml', `${engine.name()} cooking mode should use the selected unit and serving scale`);
  assert.equal(await page.getByLabel('Search recipes').isVisible(), false);
  const cookingStep = page.locator('.recipe-card.is-cooking [data-cooking-step]').first();
  await cookingStep.check();
  await page.getByText('1 of 1 steps complete').waitFor();
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-cooking-mode.png`, fullPage: true });
  screenshots.push(`${engine.name()}-cooking-mode.png`);
  await page.getByRole('button', { name: 'Exit cooking mode' }).click();
  assert.equal(await page.getByLabel('Search recipes').isVisible(), true);
  await page.getByRole('button', { name: 'Plan this recipe' }).click();
  await page.locator('#meal-form select[name=slot]').selectOption('breakfast');
  await page.getByLabel('Servings', { exact: true }).fill('4');
  await page.getByRole('button', { name: 'Save meal' }).click();
  await page.getByRole('heading', { name: 'Meal plan' }).waitFor();
  await page.locator('#grocery-sync-form').getByLabel('Shopping list').selectOption({ label: listName });
  await page.getByRole('button', { name: 'Sync groceries for this week' }).click();
  await page.getByText(/Groceries synced/).waitFor();
  await page.getByRole('button', { name: /Plan lunch on/ }).first().click();
  await page.locator('#meal-form select[name=recipeId]').selectOption({ label: recipeName });
  await page.getByLabel('Leftovers').check();
  await page.getByRole('button', { name: 'Save meal' }).click();
  await page.getByRole('heading', { name: 'Meal plan' }).waitFor();
  await page.getByText('Leftovers', { exact: true }).first().waitFor();
  const leftoverSync = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.pathname === '/api/meals/groceries' && response.request().method() === 'POST';
  });
  await page.getByRole('button', { name: 'Sync groceries for this week' }).click();
  assert.deepEqual(await (await leftoverSync).json(), { created: 0, updated: 0, removed: 0 },
    `${engine.name()} a separate leftover serving should not duplicate recipe groceries`);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-meal-plan.png`, fullPage: true });
  screenshots.push(`${engine.name()}-meal-plan.png`);
  await page.setViewportSize({ width: 390, height: 844 });

  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=shopping]:visible').click();
  await page.getByRole('button', { name: 'Complete Rolled oats' }).waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=inventory]:visible').click();
  await page.getByRole('button', { name: 'New stock item' }).click();
  const stockName = `Yogurt ${engine.name()}`;
  await page.getByLabel('Item name').fill(stockName);
  await page.locator('#inventory-form select[name=location]').selectOption('refrigerator');
  await page.getByLabel('Quantity').fill('2');
  await page.getByLabel('Low-stock threshold').fill('1');
  const barcode = 'UPC-A:0036000291452';
  await page.evaluate(() => Object.defineProperty(window, 'BarcodeDetector', { value: undefined, configurable: true }));
  await page.getByRole('button', { name: 'Scan barcode' }).click();
  await page.getByText(/Barcode scanning is unavailable.*Enter the barcode manually\./).waitFor();
  await page.evaluate(() => {
    Object.defineProperty(window, 'BarcodeDetector', {
      configurable: true,
      value: class { async detect() { return [{ rawValue: 'UPC-A:0036000291452' }]; } },
    });
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: async () => {
        const stream = new MediaStream();
        Object.defineProperty(stream, 'getTracks', { value: () => [{ stop() {} }] });
        return stream;
      } },
    });
    HTMLMediaElement.prototype.play = async function () {};
  });
  await page.getByRole('button', { name: 'Scan barcode' }).click();
  await page.getByLabel('Barcode (optional)').waitFor();
  await page.waitForFunction(value => document.querySelector('#inventory-form input[name=barcode]')?.value === value, barcode);
  assert.equal(await page.locator('#inventory-barcode-status').innerText(), 'Barcode captured. Save the item to keep it.');
  await page.getByRole('button', { name: 'Save stock item' }).click();
  const stock = page.locator('article').filter({ hasText: stockName });
  await stock.locator('.item-detail').filter({ hasText: `Barcode ${barcode}` }).waitFor();
  await stock.getByText('Adjust stock', { exact: true }).click();
  await stock.getByLabel('Amount').fill('1');
  const [movement] = await Promise.all([
    page.waitForResponse(response => /\/api\/inventory\/[^/]+\/stock$/.test(response.url())),
    stock.getByRole('button', { name: 'Record change' }).click(),
  ]);
  assert.equal(movement.status(), 200, 'inventory stock level should update');
  await stock.getByText('Low stock', { exact: true }).waitFor();
  await page.getByText('Stock history', { exact: true }).click();
  const stockHistory = page.locator('#inventory-history-search-form');
  await stockHistory.getByLabel('Item').fill(stockName);
  await stockHistory.getByLabel('Action').selectOption('use');
  const [stockHistoryResponse] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === '/api/inventory/history'),
    stockHistory.getByRole('button', { name: 'Search stock history' }).click(),
  ]);
  assert.equal(stockHistoryResponse.status(), 200, 'adult stock history filters should return household records');
  const matchedMovement = page.locator('.inventory-history-results article').filter({ hasText: stockName });
  await matchedMovement.getByText(/Used 1 /).waitFor();
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} inventory history view overflows at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-inventory.png`, fullPage: true });
  screenshots.push(`${engine.name()}-inventory.png`);
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=shopping]:visible').click();
  await page.getByRole('button', { name: 'Complete Rolled oats' }).waitFor();
  await page.getByText(`Breakfast oats ${engine.name()}`, { exact: true }).waitFor();
  await page.locator('.shopping-items li').filter({ hasText: `Breakfast oats ${engine.name()}` }).getByText('3 cups', { exact: true }).waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=announcements]:visible').click();
  await page.getByRole('button', { name: 'New announcement' }).click();
  await page.getByRole('group', { name: 'Audience' }).getByText('Leave every member unchecked to show this to the whole household.').waitFor();
  const announcement = `Weekend plans ${engine.name()}`;
  await page.getByLabel('Title', { exact: true }).fill(announcement);
  await page.getByLabel('Message').fill('Meet at the kitchen table.');
  await page.getByLabel('Pin to household display').check();
  await page.getByRole('button', { name: 'Publish announcement' }).click();
  await page.getByRole('heading', { name: announcement }).waitFor();

  await page.getByRole('button', { name: 'New announcement' }).click();
  const targetedAnnouncement = `Child-only reminder ${engine.name()}`;
  await page.getByLabel('Title', { exact: true }).fill(targetedAnnouncement);
  await page.getByLabel('Message').fill('Pack your library book.');
  await page.getByLabel('Pin to household display').check();
  await page.locator(`#announcement-form input[name=memberIds][value="${memberRecord.id}"]`).check();
  await page.getByRole('button', { name: 'Publish announcement' }).click();
  await page.getByRole('heading', { name: targetedAnnouncement }).waitFor();
  await page.getByText(`For ${childName}`, { exact: true }).waitFor();
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-announcements-audience.png`, fullPage: true });
  screenshots.push(`${engine.name()}-announcements-audience.png`);

  const audienceChildContext = await browser.newContext();
  const audienceChildPage = await audienceChildContext.newPage();
  await audienceChildPage.goto(baseURL);
  await audienceChildPage.locator('#auth-form').getByLabel('Username').fill(memberUsername);
  await audienceChildPage.locator('#auth-form').getByLabel('Password').fill(memberResetPassword);
  await audienceChildPage.getByRole('button', { name: 'Sign in' }).click();
  await audienceChildPage.locator('button[data-nav=more]:visible').click();
  await audienceChildPage.locator('button[data-nav=announcements]:visible').click();
  await audienceChildPage.getByRole('heading', { name: targetedAnnouncement }).waitFor();
  await audienceChildPage.getByRole('heading', { name: announcement }).waitFor();
  assert.equal(await audienceChildPage.getByRole('heading', { name: targetedAnnouncement }).count(), 1,
    'the selected child sees the targeted announcement');
  await audienceChildContext.close();

  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=members]:visible').click();
  page.once('dialog', dialog => dialog.accept());
  await memberCard.getByRole('button', { name: 'Disable account' }).click();
  await memberCard.getByText('Disabled', { exact: true }).waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=announcements]:visible').click();
  const targetedCard = page.locator('.announcement-list article').filter({ hasText: targetedAnnouncement });
  await targetedCard.getByRole('button', { name: 'Edit' }).click();
  await page.locator(`#announcement-form input[name=memberIds][value="${memberRecord.id}"]`).waitFor();
  assert.equal(await page.locator(`#announcement-form input[name=memberIds][value="${memberRecord.id}"]`).isChecked(), true,
    'editing retains a selected member after that account is disabled');
  await page.locator('#announcement-form input[name=clearInactiveTargets]').waitFor();
  await page.getByRole('button', { name: 'Publish announcement' }).click();
  await page.getByRole('heading', { name: targetedAnnouncement }).waitFor();

  const displayContext = await browser.newContext();
  const displayPage = await displayContext.newPage();
  await displayPage.goto(baseURL);
  await displayPage.locator('#auth-form').getByLabel('Username').fill(displayUsername);
  await displayPage.locator('#auth-form').getByLabel('Password').fill(displayPassword);
  await displayPage.getByRole('button', { name: 'Sign in' }).click();
  await displayPage.getByRole('heading', { name: 'Pinned announcements' }).waitFor();
  await displayPage.getByText(announcement, { exact: true }).waitFor();
  assert.equal(await displayPage.getByText(targetedAnnouncement, { exact: true }).count(), 0,
    'the read-only display does not show targeted announcements');
  await displayContext.close();

  await page.locator('button[data-nav=more]:visible').click();
  await page.getByRole('heading', { name: 'More', exact: true }).waitFor();
  await page.locator('button[data-nav=members]:visible').click();
  await memberCard.getByRole('button', { name: 'Reactivate account' }).click();
  await page.getByText('Account reactivated.').waitFor();

  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=wall]:visible').click();
  await page.getByRole('heading', { name: 'Pinned announcements' }).waitFor();
  await page.getByText(announcement, { exact: true }).waitFor();
  await page.setViewportSize({ width: 1024, height: 768 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-wall.png`, fullPage: true });
  screenshots.push(`${engine.name()}-wall.png`);
  await page.getByRole('button', { name: 'Exit display' }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=shopping]:visible').click();
  await page.getByRole('button', { name: 'Complete Rolled oats' }).waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=habits]:visible').click();
  await page.getByRole('button', { name: 'New habit' }).click();
  const habitName = `Read a book ${engine.name()}`;
  await page.getByLabel('Habit name').fill(habitName);
  await page.getByRole('button', { name: 'Save habit' }).click();
  const habit = page.locator('article').filter({ hasText: habitName });
  await habit.getByRole('button', { name: 'Check in today' }).click();
  await habit.getByText('1 day streak').waitFor();
  await habit.getByText('Next milestone: 7 consecutive check-ins').waitFor();
  const habitDate = await page.locator('.greeting .subtle').textContent();
  await page.getByRole('button', { name: 'New habit' }).click();
  const weeklyHabitName = `Practice piano ${engine.name()}`;
  await page.getByLabel('Habit name').fill(weeklyHabitName);
  await page.getByLabel('Frequency').selectOption('weekly');
  const nextWeekday = new Date(`${habitDate}T12:00:00Z`).getUTCDay();
  const weekdayChecks = page.locator('#habit-form input[name=weekdays]');
  for (let index = 0; index < 7; index += 1) {
    if (index !== nextWeekday) await weekdayChecks.nth(index).uncheck();
  }
  await page.getByRole('button', { name: 'Save habit' }).click();
  const weeklyHabit = page.locator('article').filter({ hasText: weeklyHabitName });
  await weeklyHabit.getByText('Weekly ·', { exact: false }).waitFor();
  await page.getByRole('button', { name: 'New habit' }).click();
  const intervalHabitName = `Stretch ${engine.name()}`;
  await page.getByLabel('Habit name').fill(intervalHabitName);
  await page.getByLabel('Frequency').selectOption('interval');
  await page.locator('#habit-form input[name=intervalDays]').fill('3');
  await page.getByRole('button', { name: 'Save habit' }).click();
  const intervalHabit = page.locator('article').filter({ hasText: intervalHabitName });
  await intervalHabit.getByText('Every 3 days', { exact: false }).waitFor();
  await intervalHabit.getByRole('button', { name: 'Check in today' }).click();
  await intervalHabit.getByText('1 scheduled check-in streak').waitFor();

  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=allowance]:visible').click();
  await page.locator('#allowance-form select[name=memberId]').selectOption({ label: `Child ${engine.name()}` });
  await page.locator('#allowance-form').getByLabel('Amount in USD').fill('5.50');
  await page.locator('#allowance-form').getByLabel('Description').fill(`Weekly allowance ${engine.name()}`);
  await page.getByRole('button', { name: 'Record entry' }).click();
  await page.getByText(`Weekly allowance ${engine.name()}`, { exact: true }).waitFor();
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-allowance.png`, fullPage: true });
  screenshots.push(`${engine.name()}-allowance.png`);

  const scheduleForm = page.locator('#allowance-schedule-form');
  const scheduleChildName = 'Child ' + engine.name();
  const scheduleNote = 'Scheduled allowance ' + engine.name();
  const scheduledStart = new Date();
  scheduledStart.setDate(scheduledStart.getDate() + 7);
  await scheduleForm.locator('[name=startDate]').fill([
    scheduledStart.getFullYear(), String(scheduledStart.getMonth() + 1).padStart(2, '0'),
    String(scheduledStart.getDate()).padStart(2, '0'),
  ].join('-'));
  await scheduleForm.locator('[name=memberId]').selectOption({ label: scheduleChildName });
  await scheduleForm.locator('[name=amount]').fill('4.25');
  await scheduleForm.locator('[name=note]').fill(scheduleNote);
  await scheduleForm.locator('[name=recurrence]').selectOption('monthly');
  await scheduleForm.getByRole('button', { name: 'Save schedule' }).click();
  const savedSchedule = page.locator('article.domain-row').filter({ hasText: scheduleNote });
  await savedSchedule.getByText('monthly', { exact: false }).waitFor();
  page.once('dialog', dialog => dialog.accept());
  await savedSchedule.getByRole('button', { name: 'Cancel scheduled allowance for ' + scheduleChildName }).click();
  await page.getByText('Scheduled allowance cancelled.').waitFor();
  await savedSchedule.waitFor({ state: 'detached' });

  const localToday = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Chicago' }).format(new Date());
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=maintenance]:visible').click();
  const scheduleCountBeforeTemplate = await page.locator('.main .list > article.card.domain-row').count();
  await page.getByText('Suggested maintenance templates', { exact: true }).click();
  await page.getByRole('button', { name: 'HVAC filter', exact: true }).click();
  await page.locator('#maintenance-form').getByRole('button', { name: 'Cancel' }).click();
  await page.waitForFunction(count => document.querySelectorAll('.main .list > article.card.domain-row').length === count,
    scheduleCountBeforeTemplate);
  await page.getByRole('button', { name: 'Add schedule' }).click();
  const maintenanceTitle = `HVAC filter ${engine.name()}`;
  await page.getByLabel('Task').fill(maintenanceTitle);
  await page.getByLabel('Asset name').fill(`Upstairs furnace ${engine.name()}`);
  await page.getByLabel('Category').selectOption('hvac');
  await page.getByLabel('Due date').fill(localToday);
  await page.getByLabel('Frequency').selectOption('monthly');
  await page.getByLabel('Repeat interval').fill('1');
  await page.getByLabel('Assign to').selectOption({ label: childName });
  await page.getByLabel('Estimated cost ($)').fill('18.00');
  await page.getByRole('button', { name: 'Save schedule' }).click();
  await page.getByText('Maintenance schedule saved.').waitFor();
  await page.locator('.main .list > article.card.domain-row').filter({ hasText: maintenanceTitle })
    .getByRole('button', { name: 'Mark complete' }).click();
  await page.getByLabel('Actual cost ($)').fill('24.00');
  await page.getByLabel('Notes').fill('Changed the filter.');
  await page.getByRole('button', { name: 'Save completion' }).click();
  await page.getByText('Maintenance completion saved.').waitFor();
  const maintenanceHistoryApi = await page.request.get(`${baseURL}/api/maintenance/history?date_from=${localToday}&date_to=${localToday}&category=hvac&asset=${encodeURIComponent(`Upstairs furnace ${engine.name()}`)}`);
  assert.equal(maintenanceHistoryApi.status(), 200, `${engine.name()} adult can query filtered maintenance history`);
  const maintenanceHistoryData = await maintenanceHistoryApi.json();
  assert.equal(maintenanceHistoryData.entries[0]?.costCents, 2400,
    `${engine.name()} maintenance search returns the exact completion cost`);
  const maintenanceHistoryForm = page.locator('#maintenance-history-search-form');
  await maintenanceHistoryForm.getByLabel('From').fill(localToday);
  await maintenanceHistoryForm.getByLabel('Through').fill(localToday);
  await maintenanceHistoryForm.getByLabel('Category').selectOption('hvac');
  await maintenanceHistoryForm.getByLabel('Asset').fill(`Upstairs furnace ${engine.name()}`);
  await maintenanceHistoryForm.getByRole('button', { name: 'Search history' }).click();
  await page.locator('.property-history-search').getByText(`Upstairs furnace ${engine.name()}`, { exact: true }).waitFor();
  assert.equal(await page.locator('#maintenance-history-search-form ~ .list .domain-row').count(), 1,
    `${engine.name()} maintenance filters should narrow to one completion`);
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    const layout = await page.evaluate(() => {
      const outside = Array.from(document.querySelectorAll('body *')).map(element => {
        const rect = element.getBoundingClientRect();
        return { tag: element.tagName, className: String(element.className || '').slice(0, 80), right: Math.round(rect.right) };
      }).filter(item => item.right > innerWidth + 1).sort((a, b) => b.right - a.right).slice(0, 5);
      return { viewport: innerWidth, document: document.documentElement.scrollWidth, outside };
    });
    assert.ok(layout.document <= layout.viewport,
      `${engine.name()} maintenance overflow at ${width}px: ${JSON.stringify(layout)}`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-maintenance.png`, fullPage: true });
  screenshots.push(`${engine.name()}-maintenance.png`);

  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=vehicles]:visible').click();
  await page.getByRole('button', { name: 'Add vehicle' }).click();
  await page.getByLabel('Make').fill('Toyota');
  await page.getByLabel('Model').fill('Prius');
  await page.getByLabel('Year').fill('2022');
  await page.getByLabel('Fuel type').selectOption('hybrid');
  await page.getByLabel('Nickname').fill(`Blue car ${engine.name()}`);
  await page.getByLabel('Current odometer (miles)').fill('28000');
  await page.getByLabel('Registration due').fill(localToday);
  await page.getByRole('button', { name: 'Save vehicle' }).click();
  const vehicleCard = page.locator('.main .list > article.card.domain-row').filter({ hasText: `Blue car ${engine.name()}` });
  await vehicleCard.getByRole('button', { name: 'Record service' }).click();
  await page.getByLabel('Service type').fill('Tire rotation');
  await page.getByLabel('Date performed').fill(localToday);
  await page.getByLabel('Odometer (miles)').fill('28000');
  await page.getByLabel('Next due odometer').fill('33000');
  await page.getByLabel('Repeat every (miles)').fill('5000');
  await page.getByLabel('Cost ($)').fill('75.00');
  await page.getByRole('button', { name: 'Save service' }).click();
  await vehicleCard.getByText('Service history (1)', { exact: true }).click();
  await vehicleCard.getByText('Tire rotation', { exact: true }).waitFor();
  const vehicleId = await vehicleCard.locator('button[data-service-new]').first().getAttribute('data-service-new');
  const serviceCountBeforeTireForm = (await page.request.get(`${baseURL}/api/vehicles`).then(response => response.json())).services.length;
  await vehicleCard.getByRole('button', { name: 'Tire maintenance' }).click();
  await page.getByRole('heading', { name: 'Record tire maintenance' }).waitFor();
  const tireServiceType = page.getByLabel('Service type');
  assert.equal(await tireServiceType.inputValue(), 'Tire rotation', `${engine.name()} tire form should start with an editable rotation label`);
  const tireRecordsBeforeSave = await page.request.get(`${baseURL}/api/vehicles`).then(response => response.json());
  assert.equal(tireRecordsBeforeSave.services.length, serviceCountBeforeTireForm,
    `${engine.name()} opening a tire action should not create a service record`);
  await page.getByLabel('Date performed').fill(localToday);
  await page.getByLabel('Odometer (miles)').fill('28000');
  await page.getByLabel('Next due odometer').fill('33000');
  await page.getByLabel('Repeat every (miles)').fill('5000');
  await page.getByRole('button', { name: 'Save service' }).click();
  await page.getByText('Vehicle service saved.').waitFor();
  await vehicleCard.getByText('Service history (2)', { exact: true }).click();
  assert.equal(await vehicleCard.getByText('Tire rotation', { exact: true }).count(), 2,
    `${engine.name()} dedicated tire service should be recorded in vehicle history`);

  await vehicleCard.getByRole('button', { name: 'Battery maintenance' }).click();
  await page.getByRole('heading', { name: 'Record battery maintenance' }).waitFor();
  const batteryServiceType = page.getByLabel('Service type');
  assert.equal(await batteryServiceType.inputValue(), 'Battery inspection', `${engine.name()} battery form should start with an editable inspection label`);
  assert.equal(await page.getByLabel('Repeat every (months)').inputValue(), '',
    `${engine.name()} battery action should leave the interval to the user`);
  await page.getByLabel('Date performed').fill(localToday);
  await page.getByLabel('Odometer (miles)').fill('28000');
  await page.getByLabel('Repeat every (months)').fill('12');
  await page.getByLabel('Cost ($)').fill('24.95');
  await page.getByLabel('Notes').fill('Battery inspection at the local shop.');
  await page.getByRole('button', { name: 'Save service' }).click();
  await page.getByText('Vehicle service saved.').waitFor();
  const savedVehicleData = await page.request.get(`${baseURL}/api/vehicles`).then(response => response.json());
  const savedBattery = savedVehicleData.services.find(service => service.vehicleId === vehicleId
    && service.serviceType === 'Battery inspection');
  assert.ok(savedBattery, `${engine.name()} battery inspection should persist in service history`);
  assert.equal(savedBattery.costCents, 2495, `${engine.name()} battery cost should remain exact to the cent`);
  assert.equal(savedBattery.dueOn, `${Number(localToday.slice(0, 4)) + 1}${localToday.slice(4)}`,
    `${engine.name()} battery reminder date should use the adult-entered 12-month interval`);
  await vehicleCard.getByText('Service history (3)', { exact: true }).click();
  await vehicleCard.getByText('Battery inspection', { exact: true }).waitFor();
  const vehicleHistoryForm = page.locator('#vehicle-history-search-form');
  await vehicleHistoryForm.getByLabel('From').fill(localToday);
  await vehicleHistoryForm.getByLabel('Through').fill(localToday);
  await vehicleHistoryForm.getByLabel('Vehicle').selectOption(vehicleId);
  await vehicleHistoryForm.getByLabel('Service name').fill('battery');
  await vehicleHistoryForm.getByRole('button', { name: 'Search history' }).click();
  await page.locator('.property-history-search').getByText('Battery inspection', { exact: true }).waitFor();
  assert.equal(await page.locator('#vehicle-history-search-form ~ .list .domain-row').count(), 1,
    `${engine.name()} vehicle filters should narrow to one service record`);
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} vehicles overflow at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-vehicles.png`, fullPage: true });
  screenshots.push(`${engine.name()}-vehicles.png`);

  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=budget]:visible').click();
  await page.getByRole('heading', { name: 'Budget' }).waitFor();
  const budgetMonth = localToday.slice(0, 7);
  await page.locator('details[data-panel="budget-income"] > summary').click();
  await page.locator('#budget-income-form input[name=source]').fill(`Paycheck ${engine.name()}`);
  await page.locator('#budget-income-form input[name=amount]').fill('3000.00');
  await page.getByRole('button', { name: 'Add income' }).click();
  await page.getByText(`Paycheck ${engine.name()}`, { exact: true }).waitFor();
  const incomeCard = page.locator('article.budget-ledger-row').filter({ hasText: `Paycheck ${engine.name()}` });
  await incomeCard.locator('details > summary').click();
  const correctedIncomeSource = `Paycheck corrected ${engine.name()}`;
  await incomeCard.locator('form[data-budget-income-edit] input[name=source]').fill(correctedIncomeSource);
  await incomeCard.locator('form[data-budget-income-edit] input[name=amount]').fill('3001.25');
  await incomeCard.getByRole('button', { name: 'Save income' }).click();
  await page.getByText('Income updated.').waitFor();
  await page.getByText(correctedIncomeSource, { exact: true }).waitFor();
  const updatedIncomeCard = page.locator('article.budget-ledger-row').filter({ hasText: correctedIncomeSource });
  await page.locator('details[data-panel="budget-bills"] > summary').click();
  await page.locator('#budget-bill-form input[name=title]').fill(`Electric ${engine.name()}`);
  await page.locator('#budget-bill-form input[name=category]').fill('Utilities');
  await page.locator('#budget-bill-form input[name=amount]').fill('120.50');
  await page.locator('#budget-bill-form input[name=dueOn]').fill(localToday);
  await page.getByRole('button', { name: 'Save bill' }).click();
  const billCard = page.locator('.main .list article.card.domain-row').filter({ hasText: `Electric ${engine.name()}` });
  await billCard.getByRole('button', { name: 'Record payment' }).click();
  await page.getByText('Bill payment recorded.').waitFor();
  const nextObligationDate = new Date(`${localToday}T12:00:00`);
  nextObligationDate.setDate(nextObligationDate.getDate() + 3);
  const nextObligationDay = [nextObligationDate.getFullYear(), String(nextObligationDate.getMonth() + 1).padStart(2, '0'),
    String(nextObligationDate.getDate()).padStart(2, '0')].join('-');
  await page.locator('#budget-bill-form input[name=title]').fill(`Water ${engine.name()}`);
  await page.locator('#budget-bill-form input[name=category]').fill('Utilities');
  await page.locator('#budget-bill-form input[name=amount]').fill('28.00');
  await page.locator('#budget-bill-form input[name=dueOn]').fill(nextObligationDay);
  await page.getByRole('button', { name: 'Save bill' }).click();
  await page.getByText(`Water ${engine.name()}`, { exact: true }).waitFor();
  await page.locator('details[data-panel="budget-expenses"] > summary').click();
  await page.locator('#budget-expense-form input[name=date]').fill(localToday);
  await page.locator('#budget-expense-form input[name=category]').fill('Food');
  await page.locator('#budget-expense-form input[name=description]').fill(`Groceries ${engine.name()}`);
  await page.locator('#budget-expense-form input[name=amount]').fill('15.99');
  await page.getByRole('button', { name: 'Add expense' }).click();
  await page.getByText(`Groceries ${engine.name()}`, { exact: true }).waitFor();
  const expenseCard = page.locator('article.budget-ledger-row').filter({ hasText: `Groceries ${engine.name()}` });
  await expenseCard.locator('details > summary').click();
  const correctedExpenseDescription = `Groceries corrected ${engine.name()}`;
  await expenseCard.locator('form[data-budget-expense-edit] input[name=description]').fill(correctedExpenseDescription);
  await expenseCard.locator('form[data-budget-expense-edit] input[name=amount]').fill('16.25');
  await expenseCard.getByRole('button', { name: 'Save expense' }).click();
  await page.getByText('Expense updated.').waitFor();
  await page.getByText(correctedExpenseDescription, { exact: true }).waitFor();
  const updatedExpenseCard = page.locator('article.budget-ledger-row').filter({ hasText: correctedExpenseDescription });
  await page.locator('details[data-panel="budget-targets"] > summary').click();
  await page.locator('#budget-target-form input[name=category]').fill('Dining out');
  await page.locator('#budget-target-form input[name=amount]').fill('100.00');
  await page.locator('#budget-target-form').getByRole('button', { name: 'Save target' }).click();
  await page.locator('details[data-panel="budget-targets"]').getByText('Dining out', { exact: true }).waitFor();
  await page.locator('details[data-panel="budget-goals"] > summary').click();
  await page.locator('#budget-goal-form input[name=title]').fill(`Vacation ${engine.name()}`);
  await page.locator('#budget-goal-form input[name=targetAmount]').fill('500.00');
  await page.locator('#budget-goal-form').getByRole('button', { name: 'Save goal' }).click();
  const goalCard = page.locator('.main .list article.card.domain-row').filter({ hasText: `Vacation ${engine.name()}` });
  await goalCard.locator('input[name=amount]').fill('25.00');
  await goalCard.getByRole('button', { name: 'Record deposit' }).click();
  await page.getByText('Savings deposit recorded.').waitFor();
  const [csvDownload] = await Promise.all([
    page.waitForEvent('download'), page.getByRole('link', { name: 'Export month as CSV' }).click(),
  ]);
  assert.match(csvDownload.suggestedFilename(), /household-budget\.csv/);
  assert.equal(await page.locator('#budget-month').inputValue(), budgetMonth);
  const budgetHistory = page.locator('details[data-panel="budget-history"]');
  assert.equal((await budgetHistory.locator('summary').textContent()).trim(), '12-month cash flow comparison');
  await budgetHistory.locator('summary').click();
  const displayedPeriods = budgetHistory.locator('.budget-history > article');
  assert.equal(await displayedPeriods.count(), 12, `${engine.name()} budget view should display twelve comparison months`);
  const oldestBudgetMonth = new Date(`${budgetMonth}-01T12:00:00`);
  oldestBudgetMonth.setMonth(oldestBudgetMonth.getMonth() - 11);
  const expectedOldestMonth = `${oldestBudgetMonth.getFullYear()}-${String(oldestBudgetMonth.getMonth() + 1).padStart(2, '0')}`;
  assert.equal((await displayedPeriods.first().locator('strong').textContent()).trim(), expectedOldestMonth);
  assert.equal((await displayedPeriods.last().locator('strong').textContent()).trim(), budgetMonth);
  const currentCashFlow = await displayedPeriods.last().textContent();
  assert.match(currentCashFlow, /Bills paid/);
  assert.match(currentCashFlow, /Recorded surplus \/ deficit/);
  const budgetTrends = page.locator('details[data-panel="budget-category-trends"]');
  assert.equal((await budgetTrends.locator('summary').textContent()).trim(), '12-month category trends');
  await budgetTrends.locator('summary').click();
  const foodTrend = budgetTrends.locator('.budget-trend-card').filter({ hasText: 'Food' });
  const foodPeriods = foodTrend.locator('.budget-trend-period');
  assert.equal(await foodPeriods.count(), 12, `${engine.name()} budget category trend should display twelve months`);
  assert.equal((await foodPeriods.first().locator('span').textContent()).trim(), expectedOldestMonth);
  assert.equal((await foodPeriods.last().locator('span').textContent()).trim(), budgetMonth);
  const expectedFoodAmount = await page.evaluate(async (month) => {
    const response = await fetch(`/api/budget?month=${encodeURIComponent(month)}`);
    const budget = await response.json();
    const cents = budget.expenses.filter(expense => expense.category === 'Food')
      .reduce((total, expense) => total + expense.amountCents, 0);
    return new Intl.NumberFormat(undefined, { style: 'currency', currency: 'USD' }).format(cents / 100);
  }, budgetMonth);
  assert.ok((await foodPeriods.last().textContent()).includes(expectedFoodAmount),
    `${engine.name()} Food trend should match recorded expenses (${expectedFoodAmount})`);
  const rangeForm = page.locator('#budget-range-report-form');
  await rangeForm.getByLabel('From month').fill(budgetMonth);
  await rangeForm.getByLabel('Through month').fill(budgetMonth);
  await rangeForm.getByRole('button', { name: 'Show comparison' }).click();
  const rangeRows = page.locator('.budget-range-table tbody tr');
  await rangeRows.first().getByRole('rowheader', { name: budgetMonth }).waitFor();
  assert.equal(await rangeRows.count(), 2, `${engine.name()} custom budget comparison should show the month and total`);
  const [rangeCsvDownload] = await Promise.all([
    page.waitForEvent('download'), page.getByRole('link', { name: 'Export this range as CSV' }).click(),
  ]);
  assert.match(rangeCsvDownload.suggestedFilename(), /household-budget\.csv/);
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} budget overflow at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-budget.png`, fullPage: true });
  screenshots.push(`${engine.name()}-budget.png`);
  const incomeId = await updatedIncomeCard.locator('button[data-budget-income-archive]').getAttribute('data-budget-income-archive');
  const expenseId = await updatedExpenseCard.locator('button[data-budget-expense-archive]').getAttribute('data-budget-expense-archive');
  const activeBudgetBeforeArchive = await page.evaluate(async month => {
    const response = await fetch(`/api/budget?month=${encodeURIComponent(month)}`);
    return response.json();
  }, budgetMonth);
  const incomeAmount = activeBudgetBeforeArchive.income.find(entry => entry.id === incomeId).amountCents;
  const expenseAmount = activeBudgetBeforeArchive.expenses.find(entry => entry.id === expenseId).amountCents;
  page.on('dialog', dialog => dialog.accept());
  await updatedIncomeCard.locator(`button[data-budget-income-archive="${incomeId}"]`).click();
  await page.getByText('Income record archived.').waitFor();
  await updatedExpenseCard.locator(`button[data-budget-expense-archive="${expenseId}"]`).click();
  await page.getByText('Expense record archived.').waitFor();
  const archivedBudget = await page.evaluate(async month => {
    const response = await fetch(`/api/budget?month=${encodeURIComponent(month)}`);
    return response.json();
  }, budgetMonth);
  assert.equal(archivedBudget.income.some(entry => entry.id === incomeId), false,
    `${engine.name()} archived income should leave the active list`);
  assert.equal(archivedBudget.expenses.some(entry => entry.id === expenseId), false,
    `${engine.name()} archived expenses should leave the active list`);
  assert.equal(archivedBudget.summary.incomeCents, activeBudgetBeforeArchive.summary.incomeCents - incomeAmount,
    `${engine.name()} archived income should leave monthly totals`);
  assert.equal(archivedBudget.summary.expenseCents, activeBudgetBeforeArchive.summary.expenseCents - expenseAmount,
    `${engine.name()} archived expense should leave monthly totals`);
  const archivePanel = page.locator('details[data-panel="budget-archived"]');
  await archivePanel.locator('summary').click();
  await archivePanel.locator(`button[data-budget-income-restore="${incomeId}"]`).click();
  await page.getByText('Income record restored.').waitFor();
  if (!(await archivePanel.evaluate(element => element.open))) await archivePanel.locator('summary').click();
  await archivePanel.locator(`button[data-budget-expense-restore="${expenseId}"]`).click();
  await page.getByText('Expense record restored.').waitFor();
  const restoredBudget = await page.evaluate(async month => {
    const response = await fetch(`/api/budget?month=${encodeURIComponent(month)}`);
    return response.json();
  }, budgetMonth);
  assert.equal(restoredBudget.income.some(entry => entry.id === incomeId), true,
    `${engine.name()} restored income returns to the active list`);
  assert.equal(restoredBudget.expenses.some(entry => entry.id === expenseId), true,
    `${engine.name()} restored expense returns to the active list`);
  assert.equal(restoredBudget.summary.incomeCents, activeBudgetBeforeArchive.summary.incomeCents,
    `${engine.name()} restored income returns the month to its prior total`);
  assert.equal(restoredBudget.summary.expenseCents, activeBudgetBeforeArchive.summary.expenseCents,
    `${engine.name()} restored expense returns the month to its prior total`);

  const olderMonthDate = new Date(`${budgetMonth}-01T12:00:00`);
  olderMonthDate.setMonth(olderMonthDate.getMonth() - 1);
  const olderMonth = `${olderMonthDate.getFullYear()}-${String(olderMonthDate.getMonth() + 1).padStart(2, '0')}`;
  const olderExpenseDate = `${olderMonth}-12`;
  const crossMonthDescription = `Cross month service ${engine.name()}`;
  await Promise.all([
    page.waitForResponse(response => response.url().includes(`/api/budget?month=${olderMonth}`)),
    page.locator('#budget-month').fill(olderMonth),
  ]);
  const olderExpensesPanel = page.locator('details[data-panel="budget-expenses"]');
  if (!(await olderExpensesPanel.evaluate(element => element.open))) await olderExpensesPanel.locator('summary').click();
  await page.locator('#budget-expense-form input[name=date]').fill(olderExpenseDate);
  await page.locator('#budget-expense-form input[name=category]').fill('Repairs');
  await page.locator('#budget-expense-form input[name=description]').fill(crossMonthDescription);
  await page.locator('#budget-expense-form input[name=amount]').fill('18.50');
  await page.locator('#budget-expense-form').getByRole('button', { name: 'Add expense' }).click();
  await page.getByText('Expense recorded.').waitFor();
  const olderExpenseCard = page.locator('.main article.budget-ledger-row').filter({ hasText: crossMonthDescription });
  const olderExpenseId = await olderExpenseCard.locator('[data-budget-expense-archive]').getAttribute('data-budget-expense-archive');
  await olderExpenseCard.locator(`[data-budget-expense-archive="${olderExpenseId}"]`).click();
  await page.getByText('Expense record archived.').waitFor();
  await Promise.all([
    page.waitForResponse(response => response.url().includes(`/api/budget?month=${budgetMonth}`)),
    page.locator('#budget-month').fill(budgetMonth),
  ]);
  const archiveSearchForm = page.locator('#budget-archive-search-form');
  await archiveSearchForm.locator('[name=query]').fill(crossMonthDescription);
  await archiveSearchForm.locator('[name=kind]').selectOption('expense');
  const searchRequestPromise = page.waitForRequest(request => request.url().endsWith('/api/budget/archive-search'));
  await archiveSearchForm.getByRole('button', { name: 'Search archive' }).click();
  const searchRequest = await searchRequestPromise;
  assert.equal(searchRequest.method(), 'POST', `${engine.name()} archive searches should use POST`);
  assert.equal(new URL(searchRequest.url()).search, '', `${engine.name()} archive search terms should stay out of the URL`);
  assert.equal(searchRequest.postDataJSON().query, crossMonthDescription);
  const crossMonthResult = page.locator('.budget-archive-search article.budget-ledger-row')
    .filter({ hasText: crossMonthDescription });
  await crossMonthResult.waitFor();
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-budget-archive-search.png`, fullPage: true });
  screenshots.push(`${engine.name()}-budget-archive-search.png`);
  await crossMonthResult.locator(`[data-budget-expense-restore="${olderExpenseId}"]`).click();
  await page.getByText('Expense record restored.').waitFor();
  const restoredOlderMonth = await page.evaluate(async month => {
    const response = await fetch(`/api/budget?month=${encodeURIComponent(month)}`);
    return response.json();
  }, olderMonth);
  assert.ok(restoredOlderMonth.expenses.some(entry => entry.id === olderExpenseId),
    `${engine.name()} can restore a matching archive record from outside the selected month`);

  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=devotional]:visible').click();
  await page.getByRole('heading', { name: 'Devotional & prayer' }).waitFor();
  const devotionalTitle = `Family reading ${engine.name()}`;
  await page.locator('#devotional-create input[name=title]').fill(devotionalTitle);
  await page.locator('#devotional-create input[name=scriptureReference]').fill('Psalm 23:1–6');
  await page.locator('#devotional-create textarea[name=content]').fill('A family supplied reflection.');
  await page.getByRole('button', { name: 'Save reading', exact: true }).click();
  const devotionalCard = page.locator('.devotional-card').filter({ hasText: devotionalTitle });
  await devotionalCard.getByText('A family supplied reflection.').waitFor();
  await devotionalCard.getByLabel('My private note').fill('A personal thought.');
  await devotionalCard.getByRole('button', { name: 'Save my note' }).click();
  await page.getByText('Private note saved.').waitFor();
  const plan = page.locator('#reading-plan-create');
  await plan.locator('input[name=title]').fill(`Two day plan ${engine.name()}`);
  await plan.locator('input[name=reference1]').fill('Psalm 1');
  await plan.locator('textarea[name=content1]').fill('Read the passage.');
  await plan.locator('input[name=reference2]').fill('Psalm 2');
  await plan.locator('textarea[name=content2]').fill('Discuss the passage.');
  await plan.locator('input[name=reminderTime]').fill('08:45');
  await plan.getByRole('button', { name: 'Save reading plan' }).click();
  await page.getByText('Reading plan saved.').waitFor();
  const planCard = page.locator('.devotional-card').filter({ hasText: `Two day plan ${engine.name()}` });
  await planCard.getByText('Psalm 1', { exact: false }).waitFor();
  assert.equal(await planCard.locator('input[name=reminderTime]').inputValue(), '08:45');
  await planCard.locator('input[name=reminderTime]').fill('09:10');
  const reminderUpdate = page.waitForResponse(response => response.url().endsWith('/reminder') && response.request().method() === 'PUT');
  await planCard.getByRole('button', { name: 'Save reminder' }).click();
  assert.equal((await reminderUpdate).status(), 200, `${engine.name()} should save the reminder time`);
  await page.getByText('Reading reminder saved.').waitFor();
  assert.equal(await planCard.locator('input[name=reminderTime]').inputValue(), '09:10');
  await planCard.locator('[data-plan-edit] summary').click();
  const planEdit = planCard.locator('form[data-plan-update]');
  await planEdit.locator('input[name=title]').fill(`Unsaved plan ${engine.name()}`);
  await planEdit.getByRole('button', { name: 'Add a reading day' }).click();
  assert.equal(await planEdit.locator('[data-plan-day]').count(), 3);
  await page.evaluate(() => document.activeElement?.blur());
  await page.evaluate(() => window.dispatchEvent(new Event('offline')));
  assert.equal(await planEdit.locator('input[name=title]').inputValue(), `Unsaved plan ${engine.name()}`,
    `${engine.name()} should retain a blurred plan draft through an offline refresh`);
  assert.equal(await planEdit.locator('[data-plan-day]').count(), 3, 'the newly added day remains in the draft');
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await planEdit.locator('[data-plan-day]').nth(2).getByRole('button', { name: 'Remove day 3' }).click();
  assert.equal(await planEdit.locator('[data-plan-day]').count(), 2);
  await planEdit.locator('input[name=title]').fill(`Revised plan ${engine.name()}`);
  await planEdit.locator('[data-plan-day]').nth(0).locator('input[name=scriptureReference]').fill('Psalm 1:1-3');
  await planEdit.locator('[data-plan-day]').nth(0).locator('textarea[name=content]').fill('Revised family reading.');
  await planEdit.getByRole('button', { name: 'Add a reading day' }).click();
  assert.equal(await planEdit.locator('[data-plan-day]').count(), 3);
  await planEdit.locator('[data-plan-day]').nth(2).locator('input[name=scriptureReference]').fill('Psalm 3');
  await planEdit.locator('[data-plan-day]').nth(2).locator('textarea[name=content]').fill('A new final reading.');
  await planEdit.locator('[data-plan-day]').nth(2).getByRole('button', { name: 'Remove day 3' }).click();
  assert.equal(await planEdit.locator('[data-plan-day]').count(), 2);
  await planEdit.getByRole('button', { name: 'Add a reading day' }).click();
  await planEdit.locator('[data-plan-day]').nth(2).locator('input[name=scriptureReference]').fill('Psalm 3');
  await planEdit.locator('[data-plan-day]').nth(2).locator('textarea[name=content]').fill('A new final reading.');
  const planId = await planEdit.getAttribute('data-plan-update');
  const planUpdate = page.waitForResponse(response => response.url().endsWith(`/api/devotional/plans/${planId}`)
    && response.request().method() === 'PUT');
  await planEdit.getByRole('button', { name: 'Save plan changes' }).click();
  assert.equal((await planUpdate).status(), 200, `${engine.name()} should update the reading plan`);
  await page.getByText('Reading plan updated.').waitFor();
  const revisedPlanCard = page.locator('.devotional-card').filter({ hasText: `Revised plan ${engine.name()}` });
  assert.equal(await revisedPlanCard.locator('h2').first().textContent(), `Revised plan ${engine.name()}`);
  assert.equal(await revisedPlanCard.locator('input[name=reminderTime]').inputValue(), '09:10', 'editing content preserves the reminder');
  await revisedPlanCard.locator('.reading-days').getByText('Psalm 1:1-3', { exact: false }).waitFor();
  await revisedPlanCard.locator('.reading-days').getByText('A new final reading.').waitFor();
  await revisedPlanCard.locator('button[data-reading-progress]').first().click();
  await page.getByText('Reading marked complete.').waitFor();
  await page.locator('#prayer-create input[name=title]').fill(`Safe travels ${engine.name()}`);
  await page.locator('#prayer-create textarea[name=details]').fill('Keep our family safe.');
  await page.getByRole('button', { name: 'Add prayer request' }).click();
  const prayerCard = page.locator('.devotional-card').filter({ hasText: `Safe travels ${engine.name()}` });
  await prayerCard.getByRole('button', { name: 'Mark answered' }).click();
  await page.getByText('Prayer response saved.').waitFor();
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} devotional overflow at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-devotional.png`, fullPage: true });
  screenshots.push(`${engine.name()}-devotional.png`);

  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=emergency]:visible').click();
  await page.getByRole('heading', { name: 'Emergency information', exact: true }).waitFor();
  const contactTitle = `Trusted neighbor ${engine.name()}`;
  await page.locator('#emergency-create select[name=category]').selectOption('trusted_contact');
  await page.locator('#emergency-create input[name=title]').fill(contactTitle);
  await page.locator('#emergency-create input[name=contactName]').fill('Sam Neighbor');
  await page.locator('#emergency-create input[name=relationship]').fill('Next door');
  await page.locator('#emergency-create input[name=phone]').fill('555-0120');
  await page.locator('#emergency-create input[name=address]').fill('Across the street');
  await page.getByRole('button', { name: 'Save emergency information' }).click();
  const contactCard = page.locator('.main article.card.domain-row').filter({ hasText: contactTitle });
  await contactCard.getByText('555-0120').waitFor();
  await contactCard.getByText('Edit record', { exact: true }).click();
  const contactEdit = contactCard.locator('form[data-emergency-edit]');
  await contactEdit.locator('input[name=phone]').fill('555-0121');
  await contactEdit.getByRole('button', { name: 'Save changes' }).click();
  await page.getByText('Emergency information updated.').waitFor();
  await contactCard.getByText('555-0121').waitFor();
  const medicalTitle = `Allergy note ${engine.name()}`;
  await page.locator('#emergency-create select[name=category]').selectOption('medical');
  await page.locator('#emergency-create input[name=title]').fill(medicalTitle);
  await page.locator('#emergency-create textarea[name=details]').fill('Household-provided allergy information.');
  await page.getByRole('button', { name: 'Save emergency information' }).click();
  const medicalCard = page.locator('.main article.card.domain-row').filter({ hasText: medicalTitle });
  await medicalCard.locator('.emergency-details').getByText('Household-provided allergy information.', { exact: true }).waitFor();
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} emergency information overflow at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-emergency.png`, fullPage: true });
  screenshots.push(`${engine.name()}-emergency.png`);

  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=documents]:visible').click();
  await page.getByRole('heading', { name: 'Documents', exact: true }).waitFor();
  const documentTitle = `School form ${engine.name()}`;
  const png = householdPreviewPng();
  await page.locator('#document-upload input[name=file]').setInputFiles({
    name: `school-${engine.name()}.png`, mimeType: 'image/png', buffer: png,
  });
  await page.locator('#document-upload input[name=title]').fill(documentTitle);
  await page.locator('#document-upload select[name=category]').selectOption('school');
  await page.locator('#document-upload select[name=attachment]').selectOption({ label: `Event: ${eventTitle}` });
  await page.getByRole('button', { name: 'Upload document' }).click();
  await page.getByText('Document uploaded.').waitFor();
  const familyDocument = page.locator('article.document-card').filter({ hasText: documentTitle });
  await familyDocument.getByText(`Event: ${eventTitle}`, { exact: false }).waitFor();
  const previewImage = familyDocument.locator('img.document-preview');
  await previewImage.waitFor();
  await previewImage.scrollIntoViewIfNeeded();
  await page.waitForFunction(() => {
    const image = document.querySelector('article.document-card img.document-preview');
    return image?.complete && image.naturalWidth >= 100 && image.naturalHeight >= 50;
  });
  const pdfTitle = `School PDF ${engine.name()}`;
  await page.locator('#document-upload input[name=file]').setInputFiles({
    name: `school-${engine.name()}.pdf`, mimeType: 'application/pdf', buffer: householdPreviewPdf(),
  });
  await page.locator('#document-upload input[name=title]').fill(pdfTitle);
  const pdfPreviewResponse = page.waitForResponse(response => /\/api\/documents\/[^/]+\/preview$/.test(response.url()));
  await page.getByRole('button', { name: 'Upload document' }).click();
  await page.getByText('Document uploaded.').waitFor();
  const pdfCard = page.locator('article.document-card').filter({ hasText: pdfTitle });
  const pdfFrame = pdfCard.locator('iframe.document-pdf-preview');
  await pdfFrame.waitFor();
  await pdfFrame.scrollIntoViewIfNeeded();
  const pdfPreview = await pdfPreviewResponse;
  assert.equal(pdfPreview.status(), 200, `${engine.name()} PDF preview should be authorized and load`);
  assert.equal(pdfPreview.headers()['content-type'], 'application/pdf');
  assert.match(pdfPreview.headers()['cache-control'], /no-store/);
  assert.equal(pdfPreview.headers()['x-frame-options'], 'SAMEORIGIN');
  assert.match(pdfPreview.headers()['content-security-policy'], /sandbox/);
  assert.equal(await pdfFrame.getAttribute('sandbox'), '');
  assert.ok(await pdfFrame.isVisible(), `${engine.name()} PDF preview frame should be visible`);
  const restrictedPdfTitle = `Adult medical PDF ${engine.name()}`;
  await page.locator('#document-upload input[name=file]').setInputFiles({
    name: `medical-${engine.name()}.pdf`, mimeType: 'application/pdf', buffer: householdPreviewPdf(),
  });
  await page.locator('#document-upload input[name=title]').fill(restrictedPdfTitle);
  await page.locator('#document-upload select[name=category]').selectOption('medical');
  await page.locator('#document-upload select[name=accessScope]').selectOption('adults');
  await page.getByRole('button', { name: 'Upload document' }).click();
  await page.getByText('Document uploaded.').waitFor();
  const restrictedPdfCard = page.locator('article.document-card').filter({ hasText: restrictedPdfTitle });
  await restrictedPdfCard.waitFor();
  const restrictedPdfPreviewPath = await restrictedPdfCard.locator('iframe.document-pdf-preview').getAttribute('src');
  const medicalDocumentTitle = `Adult medical note ${engine.name()}`;
  await page.locator('#document-upload input[name=file]').setInputFiles({
    name: `medical-${engine.name()}.png`, mimeType: 'image/png', buffer: png,
  });
  await page.locator('#document-upload input[name=title]').fill(medicalDocumentTitle);
  await page.locator('#document-upload select[name=category]').selectOption('medical');
  await page.getByRole('button', { name: 'Upload document' }).click();
  await page.getByText('Document uploaded.').waitFor();
  await page.locator('article.document-card').filter({ hasText: medicalDocumentTitle }).waitFor();
  const familyDownloadPath = await familyDocument.locator('a').getAttribute('href');
  const medicalDownloadPath = await page.locator('article.document-card').filter({ hasText: medicalDocumentTitle })
    .locator('a').getAttribute('href');
  await page.locator('#document-search input[name=q]').fill('school form');
  const filteredDocuments = page.waitForResponse(response => response.url().endsWith('/api/documents/search')
    && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Search documents' }).click();
  assert.equal((await filteredDocuments).status(), 200);
  await familyDocument.getByText(documentTitle, { exact: true }).waitFor();
  await page.locator('article.document-card').filter({ hasText: medicalDocumentTitle }).waitFor({ state: 'detached' });
  assert.equal(await page.getByText(medicalDocumentTitle, { exact: true }).count(), 0,
    `${engine.name()} document search should filter unrelated records`);
  await page.locator('#document-search input[name=q]').fill('');
  const restoredDocuments = page.waitForResponse(response => response.url().endsWith('/api/documents/search')
    && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Search documents' }).click();
  assert.equal((await restoredDocuments).status(), 200);
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} documents overflow at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-documents.png`, fullPage: true });
  screenshots.push(`${engine.name()}-documents.png`);

  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=photos]:visible').click();
  await page.getByRole('heading', { name: 'Photos', exact: true }).waitFor();
  const photoCaption = `Family park ${engine.name()}`;
  await page.locator('#photo-upload input[name=files]').setInputFiles({
    name: `family-${engine.name()}.png`, mimeType: 'image/png', buffer: householdPreviewPng(),
  });
  await page.locator('#photo-upload input[name=album]').fill(`Family ${engine.name()}`);
  await page.locator('#photo-upload input[name=caption]').fill(photoCaption);
  await page.locator('#photo-upload input[name=displayAllowed]').check();
  await page.getByRole('button', { name: 'Upload media' }).click();
  await page.getByText('Photo uploaded.').waitFor();
  const savedPhoto = page.locator('article.photo-card').filter({ hasText: photoCaption });
  await savedPhoto.getByText('Display approved', { exact: true }).waitFor();
  await savedPhoto.getByText('Edit photo', { exact: true }).click();
  await savedPhoto.locator('form[data-photo-edit] input[name=favorite]').check();
  await savedPhoto.locator('form[data-photo-edit]').getByRole('button', { name: 'Save photo details' }).click();
  await page.getByText('Photo details saved.').waitFor();
  const slideshowSettings = page.locator('#photo-preferences-form');
  await slideshowSettings.getByLabel('Slide interval in seconds').fill('5');
  await slideshowSettings.getByLabel('Playback order').selectOption('random');
  await slideshowSettings.getByRole('button', { name: 'Save slideshow settings' }).click();
  await page.getByText('Slideshow settings saved.').waitFor();
  await page.locator('#photo-search input[name=q]').fill(photoCaption);
  const photoSearch = page.waitForResponse(response => response.url().endsWith('/api/photos/search')
    && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Search photos' }).click();
  assert.equal((await photoSearch).status(), 200);
  await savedPhoto.getByText(photoCaption, { exact: true }).waitFor();
  await page.locator('#photo-search input[name=q]').fill('');
  const allPhotos = page.waitForResponse(response => response.url().endsWith('/api/photos/search')
    && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Search photos' }).click();
  assert.equal((await allPhotos).status(), 200);
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} photo album overflows at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-photos.png`, fullPage: true });
  screenshots.push(`${engine.name()}-photos.png`);
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=settings]:visible').click();
  const photoWallSettings = page.locator('#wall-display-preferences-form');
  await photoWallSettings.getByLabel('Family photos').check();
  const enablePhotos = page.waitForResponse(response => response.url().endsWith('/api/dashboard/display-preferences')
    && response.request().method() === 'PUT');
  await photoWallSettings.getByRole('button', { name: 'Save display settings' }).click();
  const enablePhotosResponse = await enablePhotos;
  assert.equal(enablePhotosResponse.status(), 200,
    `${engine.name()} photo display settings request ${enablePhotosResponse.request().postData()} failed: ${await enablePhotosResponse.text()}`);
  await page.getByText('Household display settings saved.').waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=wall]:visible').click();
  await page.getByRole('heading', { name: 'Family photos', exact: true }).waitFor();
  const visibleWallPhoto = page.locator('.wall-photo-stage figure:not([hidden]) img');
  await visibleWallPhoto.waitFor();
  await page.waitForFunction(() => {
    const image = document.querySelector('.wall-photo-stage figure:not([hidden]) img');
    return image?.naturalWidth > 0;
  });
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    for (const height of [900, 430]) {
      await page.setViewportSize({ width, height });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        `${engine.name()} wall photos overflow at ${width}x${height}px`);
    }
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-wall-photos.png`, fullPage: true });
  screenshots.push(`${engine.name()}-wall-photos.png`);

  await page.reload();
  await page.locator('.shell').waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=members]:visible').click();
  await page.getByRole('heading', { name: 'Members' }).waitFor();
  const parentPinForm = page.locator('#parent-pin-form');
  await parentPinForm.locator('input[name=pin]').fill('539182');
  await parentPinForm.getByRole('button', { name: /^(Set|Update) parent PIN$/ }).click();
  await page.locator('#parent-pin-form').getByRole('button', { name: 'Update parent PIN' }).waitFor();
  const managedName = `Managed Sam ${engine.name()}`;
  await page.locator('#managed-child-form input[name=displayName]').fill(managedName);
  await page.locator('#managed-child-form select[name=color]').selectOption('#54768C');
  await page.locator('#managed-child-form select[name=avatar]').selectOption('fox');
  const managedDraft = await page.locator('#managed-child-form').evaluate(form => ({
    valid: form.checkValidity(), name: form.elements.namedItem('displayName').value,
    color: form.elements.namedItem('color').value, avatar: form.elements.namedItem('avatar').value,
  }));
  assert.deepEqual(managedDraft, { valid: true, name: managedName, color: '#54768C', avatar: 'fox' },
    `${engine.name()} should preserve the managed-profile form draft before submit`);
  const managedCreate = page.waitForResponse(response => response.url().endsWith('/api/members/managed-child'));
  await page.locator('#managed-child-form').getByRole('button', { name: 'Create managed profile' }).click();
  assert.equal((await managedCreate).status(), 201, `${engine.name()} managed profile should be created`);
  const managedCard = page.locator('article.card.domain-row').filter({ hasText: managedName });
  await managedCard.waitFor();
  await managedCard.locator('input[name=pin]').fill('539182');
  const childSwitch = page.waitForResponse(response => response.url().endsWith('/api/profiles/switch'));
  await managedCard.getByRole('button', { name: `Switch to ${managedName}` }).click();
  assert.equal((await childSwitch).status(), 200, `${engine.name()} managed profile switch should succeed`);
  await page.getByRole('heading', { name: 'Today', exact: true }).waitFor();
  await page.getByRole('button', { name: 'More', exact: false }).waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.getByRole('heading', { name: 'More' }).waitFor();
  await page.locator('button[data-nav=members]:visible').click();
  await page.getByRole('heading', { name: 'Members' }).waitFor();
  const returnForm = page.locator('form[data-switch-profile="return"]');
  await returnForm.locator('input[name=pin]').fill('539182');
  const parentSwitch = page.waitForResponse(response => response.url().endsWith('/api/profiles/switch'));
  await returnForm.getByRole('button', { name: 'Switch back to adult' }).click();
  assert.equal((await parentSwitch).status(), 200, `${engine.name()} return to adult should succeed`);
  await page.getByRole('heading', { name: 'Today', exact: true }).waitFor();
  await page.getByRole('button', { name: 'More', exact: false }).waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.getByRole('heading', { name: 'More' }).waitFor();
  await page.locator('button[data-nav=members]:visible').click();
  await page.getByRole('heading', { name: 'Members' }).waitFor();
  await page.locator('#invitation-form').waitFor();
  await page.locator('#invitation-form select[name=role]').selectOption('child');
  await page.locator('#invitation-form').getByRole('button', { name: 'Create invitation code' }).click();
  const invitationCode = (await page.locator('.secret-invite-code').textContent()).trim();
  assert.ok(invitationCode.length >= 40, `${engine.name()} invitation should show a one-time claim code`);
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} members screen overflow at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-members.png`, fullPage: true });
  screenshots.push(`${engine.name()}-members.png`);

  const inviteContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const invitePage = await inviteContext.newPage();
  await invitePage.goto(baseURL);
  await invitePage.getByText('Accept a household invitation', { exact: true }).click();
  await invitePage.locator('#invite-claim-form input[name=code]').fill(invitationCode);
  await invitePage.locator('#invite-claim-form input[name=displayName]').fill(`Invited ${engine.name()}`);
  await invitePage.locator('#invite-claim-form input[name=username]').fill(`invite-${engine.name()}-${Date.now()}`);
  await invitePage.locator('#invite-claim-form input[name=password]').fill(`Invited-${engine.name()}-Passphrase`);
  await invitePage.getByRole('button', { name: 'Accept invitation' }).click();
  await invitePage.locator('.shell').waitFor();
  await inviteContext.close();

  const documentChildContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const documentChildPage = await documentChildContext.newPage();
  await documentChildPage.goto(baseURL);
  await documentChildPage.locator('#auth-form').getByLabel('Username').fill(memberUsername);
  await documentChildPage.locator('#auth-form').getByLabel('Password').fill(memberResetPassword);
  await documentChildPage.getByRole('button', { name: 'Sign in' }).click();
  await documentChildPage.locator('.shell').waitFor();
  await documentChildPage.locator('button[data-nav=more]:visible').click();
  await documentChildPage.locator('button[data-nav=documents]:visible').click();
  await documentChildPage.getByText(documentTitle, { exact: true }).waitFor();
  await documentChildPage.getByText(pdfTitle, { exact: true }).waitFor();
  assert.equal(await documentChildPage.getByText(medicalDocumentTitle, { exact: true }).count(), 0,
    `${engine.name()} child must not see adult-only documents`);
  assert.equal(await documentChildPage.getByText(restrictedPdfTitle, { exact: true }).count(), 0,
    `${engine.name()} child must not see adult-only PDF records`);
  assert.equal(await documentChildPage.locator('#document-upload').count(), 0,
    `${engine.name()} child must not receive the upload form`);
  const familyDownload = await documentChildPage.request.get(`${baseURL}${familyDownloadPath}`);
  assert.equal(familyDownload.status(), 200, `${engine.name()} child can read a household document`);
  assert.equal((await documentChildPage.request.get(`${baseURL}/api/documents/targets`)).status(), 403,
    `${engine.name()} child cannot enumerate linkable records`);
  assert.equal((await documentChildPage.request.get(`${baseURL}${medicalDownloadPath}`)).status(), 404,
    `${engine.name()} child cannot directly download adult-only documents`);
  assert.equal((await documentChildPage.request.get(`${baseURL}${restrictedPdfPreviewPath}`)).status(), 404,
    `${engine.name()} child cannot directly preview adult-only PDFs`);
  await documentChildPage.locator('button[data-nav=more]:visible').click();
  await documentChildPage.locator('button[data-nav=notifications]:visible').click();
  const childReminderTitle = `Browser child reminder ${engine.name()}`;
  const childReminderForm = documentChildPage.locator('#reminder-form');
  await childReminderForm.locator('input[name=title]').fill(childReminderTitle);
  await childReminderForm.locator('select[name=category]').selectOption('habit');
  const childReminderTime = new Date(Date.now() + 2 * 24 * 60 * 60_000
    - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  await childReminderForm.locator('input[name=dueAt]').fill(childReminderTime);
  const childReminderCreated = documentChildPage.waitForResponse(response => response.url().endsWith('/api/reminders')
    && response.request().method() === 'POST');
  await childReminderForm.getByRole('button', { name: 'Save reminder' }).click();
  assert.equal((await childReminderCreated).status(), 201, `${engine.name()} child can create a self-only personal reminder`);
  const childReminderRow = documentChildPage.locator('article.card.row.notification-row').filter({ hasText: childReminderTitle });
  await childReminderRow.waitFor();
  await childReminderRow.locator('[data-reminder-edit]').click();
  const childReminderEdit = documentChildPage.locator('#reminder-edit-form');
  await childReminderEdit.locator('[name=title]').fill(`${childReminderTitle} revised`);
  const childReminderUpdated = documentChildPage.waitForResponse(response => response.url().includes('/api/reminders/')
    && response.request().method() === 'PUT');
  await childReminderEdit.getByRole('button', { name: 'Save reminder changes' }).click();
  assert.equal((await childReminderUpdated).status(), 200, `${engine.name()} child can edit their own reminder`);
  await documentChildPage.getByText(`${childReminderTitle} revised`, { exact: true }).waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=notifications]:visible').click();
  await page.getByRole('heading', { name: 'Reminders & notifications' }).waitFor();
  await page.getByText('Budget obligation', { exact: true }).first().waitFor();
  await page.getByText(`Bill due: Water ${engine.name()}`, { exact: true }).waitFor();
  const reminderTitle = `Browser reminder ${engine.name()}`;
  const reminderForm = page.locator('#reminder-form');
  await reminderForm.locator('input[name=title]').fill(reminderTitle);
  await reminderForm.locator('select[name=category]').selectOption('calendar');
  const localReminderTime = new Date(Date.now() - 10 * 60_000 - new Date().getTimezoneOffset() * 60_000)
    .toISOString().slice(0, 16);
  await reminderForm.locator('input[name=dueAt]').fill(localReminderTime);
  const preferencesResponse = page.waitForResponse(response => response.url().endsWith('/api/reminders'));
  await reminderForm.getByRole('button', { name: 'Save reminder' }).click();
  assert.equal((await preferencesResponse).status(), 201, `${engine.name()} reminder create should persist`);
  await page.waitForTimeout(1_200);
  await page.reload();
  await page.locator('.shell').waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=notifications]:visible').click();
  const unreadReminder = page.locator('.notification-row.unread').filter({ hasText: reminderTitle });
  await unreadReminder.waitFor({ timeout: 10_000 });
  await unreadReminder.getByRole('button', { name: 'Mark read' }).click();
  await page.locator('article.notification-row.read').filter({ hasText: reminderTitle }).waitFor();
  const editableTitle = `Browser editable reminder ${engine.name()}`;
  await reminderForm.locator('input[name=title]').fill(editableTitle);
  const editDueAt = new Date(Date.now() + 2 * 24 * 60 * 60_000
    - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  await reminderForm.locator('input[name=dueAt]').fill(editDueAt);
  const editableReminderCreated = page.waitForResponse(response => response.url().endsWith('/api/reminders')
    && response.request().method() === 'POST');
  await reminderForm.getByRole('button', { name: 'Save reminder' }).click();
  assert.equal((await editableReminderCreated).status(), 201, `${engine.name()} editable reminder should persist`);
  const editableReminderRow = page.locator('article.card.row.notification-row').filter({ hasText: editableTitle });
  await editableReminderRow.waitFor();
  assert.equal(await editableReminderRow.locator('[data-reminder-edit]').count(), 1,
    `${engine.name()} manual reminder should expose an edit action`);
  await editableReminderRow.locator('[data-reminder-edit]').click();
  const reminderEditForm = page.locator('#reminder-edit-form');
  await reminderEditForm.locator('[name=title]').fill(`${editableTitle} updated`);
  const billReminderRow = page.locator('article.card.row.notification-row')
    .filter({ hasText: `Bill due: Water ${engine.name()}` });
  assert.equal(await billReminderRow.locator('[data-reminder-edit]').count(), 0,
    `${engine.name()} source-linked bill reminders are edited from their bill record`);
  const reminderEditDraft = `${editableTitle} draft in progress`;
  await reminderEditForm.locator('[name=title]').fill(reminderEditDraft);
  await page.waitForTimeout(600);
  const parentRefreshAfterChildWrite = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/notifications' && response.request().method() === 'GET');
  const childBackgroundTitle = `Background child reminder ${engine.name()}`;
  const childBackgroundForm = documentChildPage.locator('#reminder-form');
  await childBackgroundForm.locator('[name=title]').fill(childBackgroundTitle);
  const childBackgroundDue = new Date(Date.now() + 3 * 24 * 60 * 60_000
    - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  await childBackgroundForm.locator('[name=dueAt]').fill(childBackgroundDue);
  const childBackgroundCreated = documentChildPage.waitForResponse(response => response.url().endsWith('/api/reminders')
    && response.request().method() === 'POST');
  await childBackgroundForm.getByRole('button', { name: 'Save reminder' }).click();
  assert.equal((await childBackgroundCreated).status(), 201,
    `${engine.name()} background child change should be accepted`);
  await parentRefreshAfterChildWrite;
  assert.equal(await reminderEditForm.locator('[name=title]').inputValue(), reminderEditDraft,
    `${engine.name()} unrelated household refresh should preserve an unsaved reminder edit`);
  await reminderEditForm.locator('[name=title]').fill(`${editableTitle} updated`);
  const editableReminderUpdated = page.waitForResponse(response => response.url().includes('/api/reminders/')
    && response.request().method() === 'PUT');
  await reminderEditForm.getByRole('button', { name: 'Save reminder changes' }).click();
  assert.equal((await editableReminderUpdated).status(), 200, `${engine.name()} manual reminder edit should persist`);
  await page.getByText(`${editableTitle} updated`, { exact: true }).waitFor();
  await documentChildContext.close();
  await page.getByText('Notification preferences', { exact: true }).waitFor();
  for (const width of [320, 375, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${engine.name()} notifications overflow at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${artifactDir}/${engine.name()}-notifications.png`, fullPage: true });
  screenshots.push(`${engine.name()}-notifications.png`);
  await page.locator('button[data-nav=more]:visible').click();
  await page.getByRole('heading', { name: 'More' }).waitFor();
  await page.locator('button[data-nav=shopping]:visible').click();
  await page.getByRole('heading', { name: 'Shopping lists' }).waitFor();
  await page.locator('#shopping-list').selectOption({ label: listName });
  await page.getByRole('button', { name: 'Complete Rolled oats' }).waitFor();
  await page.waitForFunction(() => !!navigator.serviceWorker.controller);
  const activeQueueIdentity = await page.request.get(`${baseURL}/api/me`).then(response => response.json());
  const legacyMutationId = crypto.randomUUID();
  const migratedLegacy = await page.evaluate(async ({ householdId, userId, mutationId }) => {
    const db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('household-six-offline-v1');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    await new Promise((resolve, reject) => {
      const transaction = db.transaction('mutations', 'readwrite');
      transaction.objectStore('mutations').put({ key: `legacy:${userId}`, userId, itemId: 'legacy-item',
        expectedVersion: 2, mutationId, attempt: 1, nextAt: 0 });
      transaction.oncomplete = resolve;
      transaction.onabort = () => reject(transaction.error);
    });
    db.close();
    const offline = await import('/offline.js');
    return (await offline.queuedFor(householdId, userId)).find(operation => operation.key === `legacy:${userId}`);
  }, { householdId: activeQueueIdentity.user.householdId, userId: activeQueueIdentity.user.id,
    mutationId: legacyMutationId });
  assert.equal(migratedLegacy.householdId, activeQueueIdentity.user.householdId,
    `${engine.name()} legacy intent adopts only the server-authenticated household`);
  assert.equal(migratedLegacy.operationId, legacyMutationId,
    `${engine.name()} legacy intent preserves its server idempotency ID`);
  await page.evaluate(async ({ householdId, userId, key }) => {
    const offline = await import('/offline.js');
    await offline.removeQueued(key, householdId, userId);
  }, { householdId: activeQueueIdentity.user.householdId, userId: activeQueueIdentity.user.id,
    key: `legacy:${activeQueueIdentity.user.id}` });
  await page.evaluate(async ({ householdId, userId }) => {
    const db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('household-six-offline-v1');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    await new Promise((resolve, reject) => {
      const transaction = db.transaction('mutations', 'readwrite');
      transaction.objectStore('mutations').put({ key: `foreign:${userId}`, householdId: 'another-household',
        userId, itemId: 'foreign-item', expectedVersion: 1, mutationId: crypto.randomUUID(),
        attempt: 0, nextAt: 0, status: 'pending' });
      transaction.objectStore('mutations').put({ key: `other-member:${userId}`,
        householdId, userId: 'another-member', itemId: 'other-member-item',
        expectedVersion: 1, mutationId: crypto.randomUUID(), attempt: 0, nextAt: 0, status: 'pending' });
      transaction.oncomplete = resolve;
      transaction.onabort = () => reject(transaction.error);
    });
    db.close();
  }, { householdId: activeQueueIdentity.user.householdId, userId: activeQueueIdentity.user.id });
  const queuedItemId = await page.getByRole('button', { name: 'Complete Rolled oats' }).getAttribute('data-complete');
  await context.setOffline(true);
  await page.getByRole('button', { name: 'Complete Rolled oats' }).click();
  await page.getByText(/Completion is queued/).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Review pending changes (1)' }).count(), 1,
    `${engine.name()} queue lists only operations from the signed-in household`);
  await page.getByRole('button', { name: 'Review pending changes' }).click();
  const pendingQueue = page.locator('.offline-queue-panel');
  await pendingQueue.getByText('Rolled oats', { exact: true }).waitFor();
  const queuedIntent = await page.evaluate(async itemId => {
    const db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('household-six-offline-v1');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const rows = await new Promise((resolve, reject) => {
      const request = db.transaction('mutations', 'readonly').objectStore('mutations').getAll();
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    db.close();
    return rows.find(row => row.itemId === itemId);
  }, queuedItemId);
  assert.equal(queuedIntent.householdId, activeQueueIdentity.user.householdId,
    `${engine.name()} persisted completion is bound to its authenticated household`);
  assert.equal(queuedIntent.userId, activeQueueIdentity.user.id,
    `${engine.name()} persisted completion is bound to its authenticated member`);
  assert.match(queuedIntent.operationId, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
    `${engine.name()} operation has a stable unique server idempotency UUID`);
  assert.equal(queuedIntent.status, 'pending', `${engine.name()} persisted completion exposes its durable state`);
  assert.equal(JSON.stringify(queuedIntent).includes('Rolled oats'), false,
    `${engine.name()} queue stores no item title or household text`);
  await page.evaluate(async keys => {
    const db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('household-six-offline-v1');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    await new Promise((resolve, reject) => {
      const transaction = db.transaction('mutations', 'readwrite');
      for (const key of keys) transaction.objectStore('mutations').delete(key);
      transaction.oncomplete = resolve;
      transaction.onabort = () => reject(transaction.error);
    });
    db.close();
  }, [`foreign:${activeQueueIdentity.user.id}`, `other-member:${activeQueueIdentity.user.id}`]);
  await pendingQueue.getByRole('button', { name: 'Cancel queued completion' }).click();
  await page.getByText('Queued completion cancelled.').waitFor();
  await page.getByRole('button', { name: 'Complete Rolled oats' }).waitFor();
  await page.getByRole('button', { name: 'Complete Rolled oats' }).click();
  await page.getByText(/Completion is queued/).waitFor();
  await context.setOffline(false);
  await page.waitForFunction(async () => {
    const id = document.querySelector('#shopping-list')?.value;
    if (!id) return false;
    const response = await fetch(`/api/shopping?list=${encodeURIComponent(id)}`);
    return response.ok && (await response.json()).items.some(item => item.title === 'Rolled oats' && item.completed);
  });

  const raceIdentity = await page.request.get(`${baseURL}/api/me`).then(response => response.json());
  const raceMembers = await page.request.get(`${baseURL}/api/members`).then(response => response.json());
  const raceChild = raceMembers.members.find(member => member.display_name === managedName);
  assert.ok(raceChild, `${engine.name()} profile replay test should find the managed child`);
  const childRaceTitle = `Profile replay child ${engine.name()}`;
  const childRaceTaskResponse = await page.request.post(`${baseURL}/api/items`, { data: {
    csrf: raceIdentity.csrf, mutationId: crypto.randomUUID(), kind: 'task', title: childRaceTitle,
    assignedTo: raceChild.id,
  } });
  assert.equal(childRaceTaskResponse.status(), 201,
    `${engine.name()} profile replay test should create a child-assigned task`);
  const childRaceTask = await childRaceTaskResponse.json();
  const childRaceOperation = crypto.randomUUID();
  await page.evaluate(async operation => (await import('/offline.js')).storeQueued(operation), {
    key: `${raceIdentity.user.householdId}:${raceChild.id}:${childRaceOperation}`,
    householdId: raceIdentity.user.householdId, userId: raceChild.id, itemId: childRaceTask.id,
    expectedVersion: childRaceTask.version, operationId: childRaceOperation,
    attempt: 0, nextAt: 0, status: 'pending', outcome: '',
  });

  const adultRaceTitle = `Profile replay adult ${engine.name()}`;
  const adultRaceItemId = await addShoppingItem(page, adultRaceTitle, engine);
  const adultRaceListId = await page.locator('#shopping-list').inputValue();
  await context.setOffline(true);
  await page.getByRole('button', { name: `Complete ${adultRaceTitle}` }).click();
  await page.getByText(/Completion is queued/).waitFor();
  const adultRaceUrl = `**/api/items/${adultRaceItemId}/complete`;
  let releaseAdultReplay;
  const holdAdultReplay = new Promise(resolve => { releaseAdultReplay = resolve; });
  const adultReplayRequest = page.waitForRequest(request =>
    request.url().endsWith(`/api/items/${adultRaceItemId}/complete`), { timeout: 10000 });
  await page.route(adultRaceUrl, async route => {
    await holdAdultReplay;
    await route.continue();
  });
  await context.setOffline(false);
  await adultReplayRequest;

  await page.locator('button[data-nav=more]:visible').click();
  try {
    await page.getByRole('heading', { name: 'More', exact: true }).waitFor();
  } catch (error) {
    const snapshot = await page.evaluate(() => ({
      online: navigator.onLine,
      headings: Array.from(document.querySelectorAll('h1,h2'))
        .map(element => element.textContent?.trim()).filter(Boolean),
      visibleNavigation: Array.from(document.querySelectorAll('button[data-nav]'))
        .filter(element => element.getClientRects().length)
        .map(element => ({ view: element.dataset.nav, active: element.classList.contains('active') })),
      visibleError: document.querySelector('.notice.error')?.textContent?.trim() || null,
    })).catch(() => ({ pageClosed: true }));
    console.error(`${engine.name()} failed to render More after navigation: ${JSON.stringify(snapshot)}`);
    throw error;
  }
  await page.locator('button[data-nav=members]:visible').click();
  await page.getByRole('heading', { name: 'Members', exact: true }).waitFor();
  const raceManagedCard = page.locator('article.card.domain-row').filter({ hasText: managedName });
  await raceManagedCard.locator('input[name=pin]').fill('539182');
  const childReplayResponse = page.waitForResponse(response =>
    response.url().endsWith(`/api/items/${childRaceTask.id}/complete`)
      && response.request().method() === 'POST', { timeout: 10000 });
  const raceChildSwitch = page.waitForResponse(response => response.url().endsWith('/api/profiles/switch'));
  await raceManagedCard.getByRole('button', { name: `Switch to ${managedName}` }).click();
  assert.equal((await raceChildSwitch).status(), 200, `${engine.name()} should switch during the adult replay`);
  await page.getByText(`Switched to ${managedName}.`, { exact: true }).waitFor();
  releaseAdultReplay();
  const childReplay = await childReplayResponse;
  assert.equal(childReplay.status(), 200, `${engine.name()} follow-up replay should complete the child task`);
  assert.equal(childReplay.request().postDataJSON().memberId, raceChild.id,
    `${engine.name()} follow-up replay must use the active child identity`);
  const retainedAdultOperation = await page.evaluate(async ({ householdId, memberId, itemId }) => {
    const offline = await import('/offline.js');
    return (await offline.queuedFor(householdId, memberId)).find(operation => operation.itemId === itemId);
  }, { householdId: raceIdentity.user.householdId, memberId: raceIdentity.user.id, itemId: adultRaceItemId });
  if (retainedAdultOperation) {
    assert.equal(retainedAdultOperation.status, 'pending',
      `${engine.name()} an interrupted adult operation must be recoverable after the profile switch`);
  } else {
    const adultList = await page.request.get(
      `${baseURL}/api/shopping?list=${encodeURIComponent(adultRaceListId)}`).then(response => response.json());
    assert.ok(adultList.items.some(item => item.id === adultRaceItemId && item.completed),
      `${engine.name()} an absent adult queue operation must have completed on the server`);
  }
  await page.unroute(adultRaceUrl);
  await page.waitForFunction(async ({ householdId, memberId, itemId }) => {
    const offline = await import('/offline.js');
    return !(await offline.queuedFor(householdId, memberId)).some(operation => operation.itemId === itemId);
  }, { householdId: raceIdentity.user.householdId, memberId: raceChild.id, itemId: childRaceTask.id });
  await page.locator('button[data-nav=more]:visible').click();
  await page.getByRole('heading', { name: 'More', exact: true }).waitFor();
  await page.locator('button[data-nav=members]:visible').click();
  await page.getByRole('heading', { name: 'Members', exact: true }).waitFor();
  const raceReturnForm = page.locator('form[data-switch-profile="return"]');
  await raceReturnForm.locator('input[name=pin]').fill('539182');
  const raceParentSwitch = page.waitForResponse(response => response.url().endsWith('/api/profiles/switch'));
  await raceReturnForm.getByRole('button', { name: 'Switch back to adult' }).click();
  assert.equal((await raceParentSwitch).status(), 200,
    `${engine.name()} should return to the adult after profile replay`);

  // Keep network fault injection outside the service-worker-controlled PWA context.
  const queueContext = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
  const queuePage = await queueContext.newPage();
  await queuePage.goto(baseURL);
  await queuePage.locator('#auth-form').getByLabel('Username').fill(username);
  await queuePage.locator('#auth-form').getByLabel('Password').fill(password);
  const queueLogin = queuePage.waitForResponse(response => response.url().endsWith('/api/login'));
  await queuePage.getByRole('button', { name: 'Sign in' }).click();
  assert.equal((await queueLogin).status(), 200, `${engine.name()} isolated mutation client login should succeed`);
  await queuePage.locator('.shell').waitFor();
  await queuePage.locator('button[data-nav=more]:visible').click();
  await queuePage.locator('button[data-nav=shopping]:visible').click();
  await selectShoppingList(queuePage, listName);
  const queueIdentity = await queuePage.request.get(`${baseURL}/api/me`).then(response => response.json());

  const recoveryTitle = `Offline recovery ${engine.name()}`;
  const recoveryItemId = await addShoppingItem(queuePage, recoveryTitle, engine);
  const recoveryListId = await queuePage.locator('#shopping-list').inputValue();
  const recoveryUrl = `**/api/items/${recoveryItemId}/complete`;
  const recoveryMutationIds = [];
  const recoveryResults = [];
  await queuePage.route(recoveryUrl, async route => {
    recoveryMutationIds.push(route.request().postDataJSON().mutationId);
    const response = await route.fetch();
    const responseBody = await response.body();
    recoveryResults.push(JSON.parse(responseBody.toString()));
    if (recoveryMutationIds.length === 1) {
      await route.fulfill({ status: 503, contentType: 'application/json', body: '{"error":"response was lost after commit"}' });
    }
    else await route.fulfill({ response, body: responseBody });
  });
  await queuePage.getByRole('button', { name: `Complete ${recoveryTitle}` }).click();
  try {
    await queuePage.getByText(/will retry/).waitFor();
  } catch (error) {
    const queuedState = await queuePage.evaluate(async itemId => {
      const db = await new Promise((resolve, reject) => {
        const request = indexedDB.open('household-six-offline-v1');
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      const rows = await new Promise((resolve, reject) => {
        const request = db.transaction('mutations', 'readonly').objectStore('mutations').getAll();
        request.onsuccess = () => resolve(request.result.filter(row => row.itemId === itemId));
        request.onerror = () => reject(request.error);
      });
      db.close();
      return rows;
    }, recoveryItemId);
    console.error(`${engine.name()} lost-response queue diagnostic`, { recoveryMutationIds, recoveryResults, queuedState,
      pageText: await queuePage.locator('body').innerText() });
    throw error;
  }
  const recoveryOperationId = await queuePage.evaluate(async itemId => {
    const db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('household-six-offline-v1');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const operation = await new Promise((resolve, reject) => {
      const request = db.transaction('mutations', 'readonly').objectStore('mutations').getAll();
      request.onsuccess = () => resolve(request.result.find(row => row.itemId === itemId));
      request.onerror = () => reject(request.error);
    });
    await new Promise((resolve, reject) => {
      const transaction = db.transaction('mutations', 'readwrite');
      const request = transaction.objectStore('mutations').get(operation.key);
      request.onsuccess = () => {
        const row = request.result;
        row.status = 'syncing';
        row.nextAt = 0;
        transaction.objectStore('mutations').put(row);
      };
      transaction.oncomplete = resolve;
      transaction.onabort = () => reject(transaction.error);
    });
    db.close();
    return operation.operationId;
  }, recoveryItemId);
  const recoveryReplayResponse = queuePage.waitForResponse(response =>
    response.url().endsWith(`/api/items/${recoveryItemId}/complete`)
      && response.request().postDataJSON().mutationId === recoveryOperationId);
  await queuePage.reload({ waitUntil: 'domcontentloaded' });
  const replayReceipt = await recoveryReplayResponse;
  assert.equal(replayReceipt.status(), 200, `${engine.name()} duplicate completion request returns success`);
  assert.equal(recoveryResults[1]?.version, 2,
    `${engine.name()} duplicate completion request returns its applied receipt`);
  await queuePage.waitForFunction(async ({ itemId, listId }) => {
    const response = await fetch(`/api/shopping?list=${encodeURIComponent(listId)}`);
    return response.ok && (await response.json()).items.some(item => item.id === itemId && item.completed);
  }, { itemId: recoveryItemId, listId: recoveryListId });
  assert.deepEqual(recoveryMutationIds, [recoveryOperationId, recoveryOperationId],
    `${engine.name()} replay after a lost response reuses the same idempotency UUID`);
  assert.deepEqual(recoveryResults.map(result => result.version), [2, 2],
    `${engine.name()} duplicate server delivery returns the one applied completion receipt`);
  await queuePage.unroute(recoveryUrl);
  await queuePage.locator('button[data-nav=more]:visible').click();
  await queuePage.locator('button[data-nav=shopping]:visible').click();
  await selectShoppingList(queuePage, listName);

  const conflictTitle = `Offline conflict ${engine.name()}`;
  const conflictItemId = await addShoppingItem(queuePage, conflictTitle, engine);
  await queueContext.setOffline(true);
  await queuePage.getByRole('button', { name: `Complete ${conflictTitle}` }).click();
  await queuePage.getByText(/Completion is queued/).waitFor();
  const competingCompletion = await queuePage.request.post(`${baseURL}/api/items/${conflictItemId}/complete`, {
    data: { csrf: queueIdentity.csrf, memberId: queueIdentity.user.id,
      expectedVersion: 1, mutationId: crypto.randomUUID() },
  });
  assert.equal(competingCompletion.status(), 200, `${engine.name()} another client can change the item while this device is offline`);
  const conflictUrl = `**/api/items/${conflictItemId}/complete`;
  let conflictReplayCount = 0;
  await queuePage.route(conflictUrl, async route => {
    conflictReplayCount += 1;
    await route.continue();
  });
  await queueContext.setOffline(false);
  await queuePage.getByRole('button', { name: /Review pending changes/ }).click();
  const conflictRow = queuePage.locator('.offline-queue-row[data-queue-status="conflict"]').filter({ hasText: conflictTitle });
  await conflictRow.waitFor();
  await conflictRow.getByText(/changed on another device/).waitFor();
  await queuePage.waitForTimeout(500);
  assert.equal(conflictReplayCount, 1, `${engine.name()} terminal stale writes do not retry`);
  await conflictRow.getByRole('button', { name: 'Cancel queued completion' }).click();
  await queuePage.getByText('Queued completion cancelled.').waitFor();
  await queuePage.unroute(conflictUrl);

  const reauthTitle = `Offline reauthentication ${engine.name()}`;
  const reauthItemId = await addShoppingItem(queuePage, reauthTitle, engine);
  const reauthCompletionUrl = `**/api/items/${reauthItemId}/complete`;
  await queuePage.route(reauthCompletionUrl, route => route.abort('connectionfailed'));
  await queueContext.setOffline(true);
  await queuePage.getByRole('button', { name: `Complete ${reauthTitle}` }).click();
  await queuePage.getByText(/Completion is queued/).waitFor();
  await queuePage.unroute(reauthCompletionUrl);
  await queuePage.route(reauthCompletionUrl, route => route.continue());
  await queuePage.route('**/api/me', route => route.fulfill({ status: 401, contentType: 'application/json', body: '{}' }));
  await queueContext.setOffline(false);
  await queuePage.locator('#auth-form').waitFor();
  await queuePage.unroute('**/api/me');
  assert.equal(await queuePage.locator('.offline-queue').count(), 0,
    `${engine.name()} queued changes are hidden while signed out`);
  const reauthState = await queuePage.evaluate(async ({ householdId, memberId, itemId }) => {
    const offline = await import('/offline.js');
    return (await offline.queuedFor(householdId, memberId)).find(row => row.itemId === itemId)?.status;
  }, { householdId: queueIdentity.user.householdId, memberId: queueIdentity.user.id,
    itemId: reauthItemId });
  assert.equal(reauthState, 'reauth', `${engine.name()} a 401 preserves the intent in a reauthentication state`);
  await queuePage.locator('#auth-form').getByLabel('Username').fill(username);
  await queuePage.locator('#auth-form').getByLabel('Password').fill(password);
  const reauthLogin = queuePage.waitForResponse(response => response.url().endsWith('/api/login'));
  const reauthReplay = queuePage.waitForResponse(response => response.url().endsWith(`/api/items/${reauthItemId}/complete`));
  await queuePage.getByRole('button', { name: 'Sign in' }).click();
  assert.equal((await reauthLogin).status(), 200, `${engine.name()} exact member can reauthenticate`);
  assert.equal((await reauthReplay).status(), 200, `${engine.name()} matching reauthentication successfully replays the pending completion`);
  await queuePage.waitForFunction(async ({ itemId, listId }) => {
    const response = await fetch(`/api/shopping?list=${encodeURIComponent(listId)}`);
    return response.ok && (await response.json()).items.some(item => item.id === itemId && item.completed);
  }, { itemId: reauthItemId, listId: recoveryListId });
  await queuePage.waitForFunction(async ({ householdId, memberId, itemId }) => {
    const offline = await import('/offline.js');
    return !(await offline.queuedFor(householdId, memberId)).some(row => row.itemId === itemId);
  }, { householdId: queueIdentity.user.householdId, memberId: queueIdentity.user.id,
    itemId: reauthItemId });
  const reauthQueue = await queuePage.evaluate(async ({ householdId, memberId }) => {
    const offline = await import('/offline.js');
    return offline.queuedFor(householdId, memberId);
  }, { householdId: queueIdentity.user.householdId, memberId: queueIdentity.user.id });
  assert.equal(reauthQueue.some(row => row.itemId === reauthItemId), false,
    `${engine.name()} matching reauthentication resumes and clears the queued intent`);

  await selectShoppingList(queuePage, listName);
  const retryTitle = `Offline retries ${engine.name()}`;
  const retryItemId = await addShoppingItem(queuePage, retryTitle, engine);
  await queueContext.setOffline(true);
  await queuePage.getByRole('button', { name: `Complete ${retryTitle}` }).click();
  await queuePage.waitForFunction(async ({ householdId, memberId, itemId }) => {
    const offline = await import('/offline.js');
    return (await offline.queuedFor(householdId, memberId)).some(operation => operation.itemId === itemId);
  }, { householdId: queueIdentity.user.householdId, memberId: queueIdentity.user.id, itemId: retryItemId });
  const retryOperation = await queuePage.evaluate(async ({ householdId, memberId, itemId }) => {
    const offline = await import('/offline.js');
    return (await offline.queuedFor(householdId, memberId)).find(operation => operation.itemId === itemId);
  }, { householdId: queueIdentity.user.householdId, memberId: queueIdentity.user.id, itemId: retryItemId });
  assert.ok(retryOperation, `${engine.name()} transient retry fixture should be queued`);
  assert.ok(retryOperation.attempt < 3, `${engine.name()} retry fixture should have remaining attempts`);
  const remainingRetryAttempts = 3 - retryOperation.attempt;
  let retryCount = 0;
  const retryUrl = `**/api/items/${retryItemId}/complete`;
  await queuePage.route(retryUrl, async route => {
    retryCount += 1;
    await route.fulfill({ status: 503, contentType: 'application/json', body: '{"error":"temporary"}' });
  });
  await queueContext.setOffline(false);
  await queuePage.getByRole('button', { name: /Review pending changes/ }).click();
  const failedRetryRow = queuePage.locator('.offline-queue-row[data-queue-status="failed"]').filter({ hasText: retryTitle });
  await queuePage.waitForFunction(async ({ householdId, memberId, itemId }) => {
    const offline = await import('/offline.js');
    return (await offline.queuedFor(householdId, memberId)).some(row => row.itemId === itemId && row.status === 'failed');
  }, { householdId: queueIdentity.user.householdId, memberId: queueIdentity.user.id, itemId: retryItemId },
  { timeout: 40000 });
  await failedRetryRow.waitFor();
  const exhaustedRetry = await queuePage.evaluate(async ({ householdId, memberId, itemId }) => {
    const offline = await import('/offline.js');
    return (await offline.queuedFor(householdId, memberId)).find(operation => operation.itemId === itemId);
  }, { householdId: queueIdentity.user.householdId, memberId: queueIdentity.user.id, itemId: retryItemId });
  assert.equal(exhaustedRetry?.attempt, 3, `${engine.name()} transient failures exhaust the three-attempt budget`);
  assert.equal(retryCount, remainingRetryAttempts,
    `${engine.name()} transient failures use only the attempts remaining after the initial offline request`);
  await queuePage.waitForTimeout(500);
  assert.equal(retryCount, remainingRetryAttempts, `${engine.name()} exhausted retries do not continue in the background`);
  await failedRetryRow.getByRole('button', { name: 'Cancel queued completion' }).click();
  await queuePage.getByText('Queued completion cancelled.').waitFor();
  await queuePage.unroute(retryUrl);
  const retriedOnline = queuePage.waitForResponse(response => response.url().endsWith(`/api/items/${retryItemId}/complete`));
  await queuePage.getByRole('button', { name: `Complete ${retryTitle}` }).click();
  assert.equal((await retriedOnline).status(), 200, `${engine.name()} cancellation allows a fresh online completion`);
  await queuePage.waitForFunction(async ({ itemId, listId }) => {
    const response = await fetch(`/api/shopping?list=${encodeURIComponent(listId)}`);
    return response.ok && (await response.json()).items.some(item => item.id === itemId && item.completed);
  }, { itemId: retryItemId, listId: recoveryListId });
  await queueContext.close();

  await context.setOffline(true);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Sign in' }).waitFor();
  assert.equal(await page.getByText(taskTitle).count(), 0, 'offline reload must not reveal prior member data');
  assert.equal(await page.getByText('Rolled oats').count(), 0, 'offline reload must not reveal shopping data');

  await context.setOffline(false);
  await page.reload();
  await page.waitForFunction(() => !!document.querySelector('#auth-form, .shell'));
  if (await page.locator('#auth-form').count()) {
    await page.locator('#auth-form').getByLabel('Username').fill(username);
    await page.locator('#auth-form').getByLabel('Password').fill(password);
    await page.getByRole('button', { name: 'Sign in' }).click();
  }
  await page.locator('.shell').waitFor();
  await page.locator('button[data-nav=more]:visible').click();
  await page.locator('button[data-nav=settings]:visible').click();
  await page.getByRole('heading', { name: 'Settings' }).waitFor();
  await page.getByText('Trusted-device offline access', { exact: true }).waitFor();
  assert.equal(await page.locator('#offline-vault-form input[name=personalDevice]').isChecked(), false,
    'offline records stay disabled until a personal device is explicitly enrolled');
  const vaultPassphrase = `Local-Only-${crypto.randomUUID()}-Passphrase`;
  await page.locator('#offline-vault-form input[name=personalDevice]').check();
  await page.locator('#offline-vault-form input[name=passphrase]').fill(vaultPassphrase);
  await page.locator('#offline-vault-form input[name=passphraseConfirm]').fill(vaultPassphrase);
  const vaultSaved = page.waitForResponse(response => response.url().includes('/api/calendar?')
    && response.url().includes('from=') && response.status() === 200);
  await page.getByRole('button', { name: 'Save offline access' }).click();
  await vaultSaved;
  await page.locator('p.item-detail').filter({ hasText: 'This personal device can unlock an encrypted household snapshot.' }).waitFor();
  const encryptedVault = await page.evaluate(() => new Promise((resolve, reject) => {
    const request = indexedDB.open('household-six-trusted-offline-v1', 1);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const read = db.transaction('vault', 'readonly').objectStore('vault').get('trusted-device');
      read.onsuccess = () => { resolve(read.result); db.close(); };
      read.onerror = () => reject(read.error);
    };
  }));
  const encryptedVaultText = JSON.stringify(encryptedVault);
  for (const privateValue of [taskTitle, recipeName, eventTitle, 'Rolled oats', vaultPassphrase]) {
    assert.equal(encryptedVaultText.includes(privateValue), false,
      'the IndexedDB vault stores ciphertext and metadata, not household records or the passphrase');
  }
  assert.ok(encryptedVault.expiresAt > Date.now() && encryptedVault.expiresAt <= Date.now() + 30 * 24 * 60 * 60 * 1000,
    'the saved snapshot has a bounded expiration');
  const activeSession = await page.request.get(`${baseURL}/api/me`).then(response => response.json());
  const revocationOperationId = crypto.randomUUID();
  await page.evaluate(async ({ householdId, memberId, operationId }) => {
    const offline = await import('/offline.js');
    await offline.storeQueued({ key: `${householdId}:${memberId}:${operationId}`, householdId, userId: memberId,
      itemId: 'revoked-session-test-item', expectedVersion: 1, operationId, attempt: 0, nextAt: 0, status: 'pending' });
  }, { householdId: activeSession.user.householdId, memberId: activeSession.user.id,
    operationId: revocationOperationId });
  const sessions = await page.request.get(`${baseURL}/api/sessions`).then(response => response.json());
  const currentDevice = sessions.sessions.find(session => session.current)?.id;
  assert.ok(currentDevice, 'the enrolled online session can be identified for revocation');
  await context.setOffline(true);
  const revokedResponse = await page.request.post(`${baseURL}/api/sessions/revoke`, {
    data: { deviceId: currentDevice, csrf: activeSession.csrf },
    headers: { 'X-CSRF-Token': activeSession.csrf },
  });
  assert.equal(revokedResponse.status(), 200, 'the server can revoke the enrolled session while its browser is offline');
  const revoked = await revokedResponse.json();
  assert.equal(revoked.current, true, 'the test revokes the exact enrolled browser session');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByRole('heading', { name: 'Unlock offline household' }).waitFor();
  assert.equal(await page.getByText(taskTitle).count(), 0, 'enrolled records remain hidden before local unlock');
  await page.getByLabel('Offline passphrase').fill('incorrect-passphrase');
  await page.getByRole('button', { name: 'Unlock offline household' }).click();
  await page.getByText('Could not unlock this offline snapshot.').waitFor();
  assert.equal(await page.getByText(taskTitle).count(), 0, 'wrong passphrases reveal no cached records');
  await page.getByLabel('Offline passphrase').fill(vaultPassphrase);
  await page.getByRole('button', { name: 'Unlock offline household' }).click();
  await page.getByRole('heading', { name: 'Offline household', exact: true }).waitFor();
  await page.locator('.offline-vault-shell').waitFor();
  await captureOfflineScreen(page, engine, 'home');
  await page.getByRole('button', { name: 'Calendar', exact: true }).click();
  await page.getByText(eventTitle, { exact: true }).first().waitFor();
  await captureOfflineScreen(page, engine, 'calendar');
  await page.getByRole('button', { name: 'Chores', exact: true }).click();
  await page.getByText(taskTitle, { exact: true }).waitFor();
  await captureOfflineScreen(page, engine, 'chores');
  await page.getByRole('button', { name: 'Meals', exact: true }).click();
  await page.getByText(recipeName, { exact: true }).first().waitFor();
  await captureOfflineScreen(page, engine, 'meals');
  await page.getByRole('button', { name: 'Shopping', exact: true }).click();
  await page.getByText('Rolled oats', { exact: true }).first().waitFor();
  await captureOfflineScreen(page, engine, 'shopping');
  assert.equal(await page.locator('[data-nav=budget], [data-nav=documents], [data-nav=emergency]').count(), 0,
    'offline navigation never exposes restricted modules');
  await page.getByRole('button', { name: 'Lock offline access' }).click();
  await page.getByRole('heading', { name: 'Unlock offline household' }).waitFor();
  await captureOfflineScreen(page, engine, 'locked');
  assert.equal(await page.getByText('Rolled oats', { exact: true }).count(), 0,
    'locking clears the decrypted household snapshot from the screen');
  await page.getByLabel('Offline passphrase').fill(vaultPassphrase);
  await page.getByRole('button', { name: 'Unlock offline household' }).click();
  await page.getByRole('heading', { name: 'Offline household', exact: true }).waitFor();
  await context.setOffline(false);
  await page.locator('#auth-form').waitFor();
  await page.getByText(/household session could not be verified/i).waitFor();
  assert.equal(await page.getByText('Rolled oats', { exact: true }).count(), 0,
    'a revoked server session deletes the offline vault when connectivity returns');
  const revokedQueue = await page.evaluate(async ({ householdId, memberId }) => {
    const offline = await import('/offline.js');
    return offline.queuedFor(householdId, memberId);
  }, { householdId: activeSession.user.householdId, memberId: activeSession.user.id });
  assert.equal(revokedQueue.some(operation => operation.operationId === revocationOperationId), false,
    'a revoked server session deletes queued mutations for that exact household and profile');
  await browser.close();
}

console.log(`Browser flows passed in ${engines.map(engine => engine.name()).join(' and ')}; screenshots: ${screenshots.join(', ')}`);
