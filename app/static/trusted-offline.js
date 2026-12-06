const DATABASE = 'household-six-trusted-offline-v1';
const STORE = 'vault';
const SLOT = 'trusted-device';
const SCHEMA = 1;
const MAX_BYTES = 512 * 1024;
const ITERATIONS = 310_000;
const encoder = new TextEncoder();
const decoder = new TextDecoder('utf-8', { fatal: true });

function openVault() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE, { keyPath: 'id' });
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function readRecord() {
  const db = await openVault();
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, 'readonly');
      const request = tx.objectStore(STORE).get(SLOT);
      request.onsuccess = () => resolve(request.result || null);
      request.onerror = () => reject(request.error);
    });
  } finally { db.close(); }
}

async function writeRecord(record) {
  const db = await openVault();
  try {
    await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, 'readwrite');
      tx.objectStore(STORE).put(record);
      tx.oncomplete = resolve;
      tx.onabort = () => reject(tx.error);
      tx.onerror = () => reject(tx.error);
    });
  } finally { db.close(); }
}

export async function clearTrustedSnapshot() {
  const db = await openVault();
  try {
    await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, 'readwrite');
      tx.objectStore(STORE).delete(SLOT);
      tx.oncomplete = resolve;
      tx.onabort = () => reject(tx.error);
      tx.onerror = () => reject(tx.error);
    });
  } finally { db.close(); }
}

function identityValue(identity) {
  if (!identity || typeof identity.id !== 'string' || !identity.id
      || typeof identity.householdId !== 'string' || !identity.householdId
      || typeof identity.role !== 'string') throw new Error('Invalid offline identity.');
  return JSON.stringify({ householdId: identity.householdId, memberId: identity.id, role: identity.role });
}

export async function trustedIdentityHash(identity) {
  const digest = await crypto.subtle.digest('SHA-256', encoder.encode(identityValue(identity)));
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
}

function deriveKey(passphrase, salt) {
  return crypto.subtle.importKey('raw', encoder.encode(passphrase), 'PBKDF2', false, ['deriveKey'])
    .then(material => crypto.subtle.deriveKey(
      { name: 'PBKDF2', salt, iterations: ITERATIONS, hash: 'SHA-256' }, material,
      { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']));
}

function isSnapshot(payload) {
  if (!payload || payload.version !== SCHEMA || !payload.identity
      || typeof payload.identity.id !== 'string' || typeof payload.identity.householdId !== 'string'
      || !['owner', 'admin', 'adult', 'child'].includes(payload.identity.role)
      || !payload.records || typeof payload.records !== 'object') return false;
  const records = payload.records;
  return ['calendar', 'chores', 'meals', 'shoppingLists', 'shoppingItems'].every(key => Array.isArray(records[key]))
    && records.calendar.length <= 2500 && records.chores.length <= 2500
    && records.meals.length <= 500 && records.shoppingLists.length <= 100
    && records.shoppingItems.length <= 3000;
}

export async function saveTrustedSnapshot(passphrase, identity, records, expiryDays) {
  if (typeof passphrase !== 'string' || passphrase.length < 12 || passphrase.length > 200)
    throw new Error('Use an offline passphrase between 12 and 200 characters.');
  if (![7, 14, 30].includes(expiryDays)) throw new Error('Choose a supported expiration.');
  const payload = { version: SCHEMA, identity, records };
  if (!isSnapshot(payload)) throw new Error('The offline snapshot is not valid.');
  const plaintext = encoder.encode(JSON.stringify(payload));
  if (plaintext.byteLength > MAX_BYTES) throw new Error('The household snapshot is too large for offline storage.');
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const bindingHash = await trustedIdentityHash(identity);
  const key = await deriveKey(passphrase, salt);
  const cipher = await crypto.subtle.encrypt({ name: 'AES-GCM', iv,
    additionalData: encoder.encode(`Household Six trusted offline v${SCHEMA}:${bindingHash}`) }, key, plaintext);
  const expiresAt = Date.now() + expiryDays * 24 * 60 * 60 * 1000;
  await writeRecord({ id: SLOT, schema: SCHEMA, salt, iv, cipher, bindingHash, expiresAt,
    iterations: ITERATIONS, savedAt: Date.now() });
  return { expiresAt };
}

export async function trustedSnapshotInfo() {
  const record = await readRecord();
  if (!record || record.schema !== SCHEMA) return null;
  if (!Number.isSafeInteger(record.expiresAt) || record.expiresAt <= Date.now()) {
    await clearTrustedSnapshot();
    return null;
  }
  return { expiresAt: record.expiresAt };
}

export async function clearSnapshotForDifferentIdentity(identity) {
  const record = await readRecord();
  if (record && record.bindingHash !== await trustedIdentityHash(identity)) await clearTrustedSnapshot();
}

export async function unlockTrustedSnapshot(passphrase) {
  try {
    const record = await readRecord();
    if (!record || record.schema !== SCHEMA || record.expiresAt <= Date.now()
        || record.iterations !== ITERATIONS || record.cipher?.byteLength > MAX_BYTES + 64
        || !(record.salt instanceof Uint8Array) || !(record.iv instanceof Uint8Array)
        || typeof record.bindingHash !== 'string') throw new Error('Invalid record.');
    const key = await deriveKey(passphrase, record.salt);
    const plaintext = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: record.iv,
      additionalData: encoder.encode(`Household Six trusted offline v${SCHEMA}:${record.bindingHash}`) }, key, record.cipher);
    const payload = JSON.parse(decoder.decode(plaintext));
    if (!isSnapshot(payload) || await trustedIdentityHash(payload.identity) !== record.bindingHash)
      throw new Error('Invalid snapshot.');
    return { payload, expiresAt: record.expiresAt };
  } catch {
    throw new Error('Could not unlock this offline snapshot.');
  }
}
