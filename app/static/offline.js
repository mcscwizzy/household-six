const DATABASE = 'household-six-offline-v1';
const DATABASE_VERSION = 3;
const STORE = 'mutations';
const STATES = new Set(['pending', 'syncing', 'retrying', 'reauth', 'conflict', 'failed']);
const OUTCOMES = new Set(['', 'forbidden', 'missing', 'stale', 'invalid', 'rejected', 'retry-limit']);

function openOfflineDb() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE, DATABASE_VERSION);
    request.onupgradeneeded = event => {
      const store = event.oldVersion === 0
        ? request.result.createObjectStore(STORE, { keyPath: 'key' })
        : request.transaction.objectStore(STORE);
      if (!store.indexNames.contains('member')) store.createIndex('member', 'userId');
      if (!store.indexNames.contains('identity')) store.createIndex('identity', ['householdId', 'userId']);
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function transaction(mode, operation) {
  const database = await openOfflineDb();
  try {
    return await new Promise((resolve, reject) => {
      const tx = database.transaction(STORE, mode);
      const request = operation(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(request?.result);
      tx.onabort = () => reject(tx.error || request?.error);
      tx.onerror = () => reject(tx.error || request?.error);
    });
  } finally {
    database.close();
  }
}

function validIdentity(householdId, memberId) {
  return typeof householdId === 'string' && householdId.length > 0 && householdId.length <= 128
    && typeof memberId === 'string' && memberId.length > 0 && memberId.length <= 128;
}

function normalizeOperation(operation, householdId, memberId) {
  if (!operation || !validIdentity(householdId, memberId) || operation.userId !== memberId
      || typeof operation.itemId !== 'string' || operation.itemId.length > 128
      || !Number.isSafeInteger(operation.expectedVersion) || operation.expectedVersion < 0
      || typeof operation.key !== 'string' || operation.key.length > 400) return null;

  const operationId = operation.operationId || operation.mutationId || '';
  let status = operation.status || 'pending';
  let outcome = operation.outcome || '';
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
  if (typeof operationId !== 'string' || operationId.length > 64
      || !STATES.has(status) || !OUTCOMES.has(outcome)) return null;
  if (!uuid.test(operationId)) {
    status = 'failed';
    outcome = 'invalid';
  }
  const attempt = Number.isSafeInteger(operation.attempt) && operation.attempt >= 0
    ? Math.min(operation.attempt, 3) : 0;
  const nextAt = Number.isSafeInteger(operation.nextAt) && operation.nextAt >= 0 ? operation.nextAt : 0;
  return { key: operation.key, householdId, userId: memberId, itemId: operation.itemId,
    expectedVersion: operation.expectedVersion, operationId, attempt, nextAt, status, outcome };
}

export async function queuedFor(householdId, memberId) {
  if (!validIdentity(householdId, memberId)) return [];
  const exactRows = await transaction('readonly', store => store.index('identity').getAll([householdId, memberId]));
  const memberRows = await transaction('readonly', store => store.index('member').getAll(memberId));
  const legacyRows = (memberRows || []).filter(row => row.userId === memberId && !row.householdId);
  const scoped = [...(exactRows || [])];
  for (const row of legacyRows) {
    const migrated = normalizeOperation(row, householdId, memberId);
    if (!migrated || !migrated.operationId) continue;
    await storeQueued(migrated);
    scoped.push(migrated);
  }
  return scoped;
}

export async function recoverInterruptedQueue(householdId, memberId) {
  const operations = await queuedFor(householdId, memberId);
  for (const operation of operations) {
    if (operation.status === 'syncing') {
      operation.status = 'pending';
      await storeQueued(operation);
    }
  }
  return operations;
}

export async function storeQueued(operation) {
  const normalized = normalizeOperation(operation, operation?.householdId, operation?.userId);
  if (!normalized || !normalized.operationId) throw new Error('Invalid offline completion.');
  return transaction('readwrite', store => store.put(normalized));
}

export async function removeQueued(key, householdId, memberId) {
  if (!validIdentity(householdId, memberId) || typeof key !== 'string') return;
  return transaction('readwrite', store => {
    const request = store.get(key);
    request.onsuccess = () => {
      const row = request.result;
      if (row && row.householdId === householdId && row.userId === memberId) store.delete(key);
    };
    return request;
  });
}

export async function clearQueued(householdId, memberId) {
  const rows = await queuedFor(householdId, memberId);
  await transaction('readwrite', store => {
    for (const row of rows) store.delete(row.key);
  });
}

export function clearLegacyCaches() {
  for (let i = localStorage.length - 1; i >= 0; i--) {
    const key = localStorage.key(i);
    if (key?.startsWith('hs-cache-') || key?.startsWith('hs-queue-')) localStorage.removeItem(key);
  }
}
