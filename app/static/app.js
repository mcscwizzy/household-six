import { allowanceView, habitForm, habitsView } from './members-life.js';
import { announcementsView, announcementForm, wallView } from './announcements.js';
import { inventoryForm, inventoryView } from './inventory.js';
import { startBarcodeScanner } from './barcode.js';
import { sixView } from './six.js';
import { ingredientFields, mealForm, mealView, recipeForm, recipesView } from './meals.js';
import { formatRecipeIngredient } from './recipe-units.js';
import { choreCard, choreForm, choresView } from './chores.js';
import { rewardForm, rewardsView } from './rewards.js';
import { dashboardView, TODAY_SECTION_OPTIONS, TODAY_SECTIONS } from './dashboard.js';
import { calendarForm, calendarView, moveCalendar, rangeFor } from './calendar.js';
import { householdDate, shiftDay } from './dates.js';
import { shoppingView } from './shopping.js';
import { escapeHtml as esc } from './html.js';
import { clearLegacyCaches, clearQueued, queuedFor, recoverInterruptedQueue, removeQueued, storeQueued } from './offline.js';
import { maintenanceCompleteForm, maintenanceForm, maintenanceView, vehicleForm, vehiclesView, vehicleServiceForm } from './property-care.js';
import { budgetView } from './budget.js';
import { devotionalView, planDayField } from './devotional.js';
import { emergencyView } from './emergency.js';
import { documentsView } from './documents.js';
import { notificationsView, reminderDueAt } from './notifications.js';
import { createThumbnail, photosView, startPhotoSlideshow } from './photos.js';
import { clearSnapshotForDifferentIdentity, clearTrustedSnapshot, saveTrustedSnapshot,
  trustedSnapshotInfo, unlockTrustedSnapshot } from './trusted-offline.js';
const $=s=>document.querySelector(s);const app=$('#app');
const SIGNED_OUT = 'hs-explicit-signout';
const documentUploadRequests = new WeakMap();
const photoUploadRequests = new WeakMap();
const modules={today:['Today','☀️'],calendar:['Calendar','▦'],tasks:['Chores','✓'],meals:['Meals','♨'],more:['More','⌘'],shopping:['Shopping lists','🛒'],recipes:['Recipes','🍲'],inventory:['Pantry & freezer','🥕'],rewards:['Rewards','⭐'],announcements:['Announcements','📌'],habits:['Habits','◉'],allowance:['Allowance','$'],budget:['Budget','💵'],maintenance:['Maintenance','⌂'],vehicles:['Vehicles','🚗'],devotional:['Devotional & prayer','✦'],emergency:['Emergency information','⚕'],documents:['Documents','▧'],photos:['Photos','▧'],notifications:['Reminders & notifications','🔔']};
let me=null,csrf='',screen='today',members=[],items=[],message='',error='',offline=false,authState='signed-out',live=null,quickOpen=false;
let shoppingData = null;
let shoppingList = 'default';
let shoppingMode = false;
let editingShoppingItem = null;
let loadSequence = 0;
let calendarData = null;
let calendarSubscriptionData = null;
let calendarSubscriptionsEnabled = false;
let calendarSubscriptionSaving = false;
let calendarSubscriptionBusy = '';
let calendarConflictData = null;
let calendarConflictBusy = '';
let calendarDiscoveryBusy = false;
let calendarProviderBusy = '';
const calendarProviderCalendars = { google: [], microsoft: [] };
let dashboardData = null;
let dashboardPreferences = null;
let wallDisplayPreferences = null;
let calendarState = { anchor: null, view: 'month', member: '', category: '', calendarId: '' };
let calendarDraft = null;
let calendarOccurrence = null;
let calendarAllDay = false;
let choreData = null;
let choreDay = null;
let choreHistorySearch = null;
let rewardData = null;
let domainDraft = null;
let domainSaving = false;
let mealData = null;
let recipeData = null;
const recipeDisplayPreferences = new Map();
let recipeQuery = '';
let recipeTag = '';
let mealDate = null;
let groceryList = 'default';
let sixData = null;
let sixPoll = null;
let inventoryData = null;
let inventoryLocation = '';
let inventoryHistorySearch = null;
let inventoryScanner = null;
let inventoryScanSequence = 0;
let renderedScreen = null;
let renderedMarkup = null;
let refreshTimer = null;
let latestInteraction = 0;
let queueReplay = null;
let queueReplayScope = null;
let queueReplayRequested = false;
let queueReplayNextScope = null;
let queueRetryTimer = null;
let queueRetryAt = 0;
let announcementData = null;
let showExpired = false;
let habitsData = null;
let allowanceData = null;
let sessionsData = null;
let memberSessionsData = {};
let invitationData = [];
let invitationCode = '';
let parentPinConfigured = false;
let propertyCareData = null;
let maintenanceHistorySearch = null;
let vehicleHistorySearch = null;
let budgetData = null;
let budgetMonth = null;
let budgetReportRange = null;
let budgetArchiveSearch = null;
let devotionalData = null;
let emergencyData = null;
let documentData = null;
let documentTargets = [];
let documentQuery = '';
let documentCategory = '';
let photoData = null;
let wallPhotoData = null;
let photoQuery = '';
let photoAlbum = '';
let photoFavoritesOnly = false;
let wallSlideshowTimer = null;
let notificationsData = null;
let reminderEditingId = null;
let choreStepSaving = false;
let routineOrderEditing = false;
let settingsLoading = false;
let settingsLoadFailed = false;
let trustedOfflineInfo = null;
let offlineSnapshot = null;
let offlineVaultMode = false;
let offlineUnlockError = '';
let offlineLockTimer = null;
let queuedOperations = [];
let queuePanelOpen = false;
const queueOperationsInFlight = new Set();




function resetPrivateViews() {
  stopInventoryScanner();
  habitsData = null;
  allowanceData = null;
  sessionsData = null;
  dashboardPreferences = null;
  wallDisplayPreferences = null;
  memberSessionsData = {};
  invitationData = [];
  invitationCode = '';
  parentPinConfigured = false;
  propertyCareData = null;
  maintenanceHistorySearch = null;
  vehicleHistorySearch = null;
  budgetData = null;
  budgetMonth = null;
  budgetReportRange = null;
  budgetArchiveSearch = null;
  devotionalData = null;
  emergencyData = null;
  documentData = null;
  documentTargets = [];
  documentQuery = '';
  documentCategory = '';
  photoData = null;
  wallPhotoData = null;
  photoQuery = '';
  photoAlbum = '';
  photoFavoritesOnly = false;
  clearInterval(wallSlideshowTimer);
  wallSlideshowTimer = null;
  notificationsData = null;
  reminderEditingId = null;
  choreStepSaving = false;
  routineOrderEditing = false;
  settingsLoading = false;
  settingsLoadFailed = false;
  queuedOperations = [];
  queuePanelOpen = false;
  queueReplayRequested = false;
  queueReplayNextScope = null;
  queueOperationsInFlight.clear();
  if (queueRetryTimer) clearTimeout(queueRetryTimer);
  queueRetryTimer = null;
  queueRetryAt = 0;
  announcementData = null;
  showExpired = false;
  inventoryData = null;
  inventoryLocation = '';
  inventoryHistorySearch = null;
  renderedScreen = null;
  renderedMarkup = null;
  clearTimeout(refreshTimer);
  sixData = null;
  clearTimeout(sixPoll);
  mealData = null;
  recipeData = null;
  recipeDisplayPreferences.clear();
  recipeQuery = '';
  recipeTag = '';
  mealDate = null;
  groceryList = 'default';
  choreData = null;
  choreDay = null;
  choreHistorySearch = null;
  rewardData = null;
  domainDraft = null;
  calendarData = null;
  calendarSubscriptionData = null;
  calendarSubscriptionsEnabled = false;
  calendarSubscriptionSaving = false;
  calendarSubscriptionBusy = '';
  calendarConflictData = null;
  calendarConflictBusy = '';
  dashboardData = null;
  calendarState = { anchor: null, view: 'month', member: '', category: '', calendarId: '' };
  calendarDraft = null;
  calendarOccurrence = null;
  shoppingData = null;
  shoppingList = 'default';
  shoppingMode = false;
  editingShoppingItem = null;
  loadSequence++;
}

async function expireLocalSession(){try{await clearTrustedSnapshot()}catch{}clearLegacyCaches();resetPrivateViews();clearOfflineSnapshotMemory();me=null;csrf='';members=[];items=[];offline=false;authState='signed-out';if(live){live.close();live=null}renderAuth(false)}
clearLegacyCaches();
function changedFromDefault(form) {
  return Array.from(form.elements).some(element => {
    if (element.disabled || ['submit', 'button', 'reset'].includes(element.type)) return false;
    if (element.type === 'file') return !!element.files?.length;
    if (element.type === 'checkbox' || element.type === 'radio') return element.checked !== element.defaultChecked;
    if (element.tagName === 'SELECT') {
      const selected = Array.from(element.selectedOptions, option => option.value).join('\u0000');
      let initialOptions = Array.from(element.options).filter(option => option.defaultSelected);
      if (!initialOptions.length && !element.multiple) initialOptions = [element.options[0]].filter(Boolean);
      const initial = initialOptions.map(option => option.value).join('\u0000');
      return selected !== initial;
    }
    return 'defaultValue' in element && element.value !== element.defaultValue;
  });
}
function markFormClean(form) {
  for (const element of form.elements) {
    if (element.type === 'checkbox' || element.type === 'radio') element.defaultChecked = element.checked;
    else if (element.tagName === 'SELECT') {
      for (const option of element.options) option.defaultSelected = option.selected;
    } else if ('defaultValue' in element) element.defaultValue = element.value;
  }
}
function formHasDraft(){
  if (['calendar-form', 'chore-form', 'reward-form', 'meal-form', 'recipe-form','inventory-form','announcement-form','habit-form','maintenance-form','vehicle-form','vehicle-service-form','budget-bill-form','budget-goal-form'].includes(screen) || document.querySelector('#calendar-import input')?.files?.length) return true;
  const subscriptionForm = document.querySelector('#calendar-subscription-form');
  if (screen === 'calendar' && subscriptionForm
      && (document.activeElement?.closest('#calendar-subscription-form') || changedFromDefault(subscriptionForm))) return true;
  if (screen === 'devotional') {
    const devotionalForms = [...document.querySelectorAll('.devotional-form')];
    if (document.activeElement?.closest('.devotional-form') || devotionalForms.some(changedFromDefault)) return true;
    if (devotionalForms.some(form => form.matches('.devotional-plan-edit-form')
        && Number(form.dataset.initialDayCount) !== form.querySelectorAll('[data-plan-day]').length)) return true;
  }
  if (screen === 'emergency' && document.activeElement?.closest('.emergency-form')) return true;
  if (screen === 'documents' && document.activeElement?.closest('.document-form')) return true;
  if (screen === 'photos') {
    const photoForms = [...document.querySelectorAll('.photo-form')];
    if (document.activeElement?.closest('.photo-form') || photoForms.some(changedFromDefault)
        || [...document.querySelectorAll('#photo-upload input[type=file]')].some(input => input.files?.length)) return true;
  }
  if (['members', 'settings'].includes(screen)) {
    const accountForms = 'form[data-profile-id],form[data-member-reset],form[data-switch-profile],#profile-form,#password-form,#member-form,#invitation-form,#managed-child-form,#parent-pin-form,#wall-display-preferences-form';
    if (document.activeElement?.closest(accountForms)) return true;
    if (Array.from(document.querySelectorAll(accountForms)).some(changedFromDefault)) return true;
  }
  if (screen === 'notifications') {
    const reminderForm = document.querySelector('#reminder-edit-form');
    if (reminderForm && (document.activeElement?.closest('#reminder-edit-form')
        || changedFromDefault(reminderForm))) return true;
  }
  if (screen === 'allowance' && document.activeElement?.closest('#allowance-form')) return true;
  if (screen === 'budget' && document.activeElement?.closest('.budget-form')) return true;
  if (screen === 'inventory' && document.activeElement?.closest('.inventory-stock-form')) return true;
  if (screen === 'six') {
    const sixForms = [...document.querySelectorAll('#six-form, form[data-six-edit]')];
    if (document.activeElement?.closest('#six-form, form[data-six-edit]') || sixForms.some(changedFromDefault)) return true;
  }
  const shoppingForm = document.activeElement?.closest('#shopping-item-form, #shopping-list-form');
  if (shoppingForm || editingShoppingItem) return screen === 'shopping';
if(!screen.startsWith('new:'))return false;const form=$('#item-form');return !!form&&(form.contains(document.activeElement)||Array.from(new FormData(form).values()).some(Boolean))}
function setNotice(text,isError=false){message=isError?'':text;error=isError?text:'';render()}
async function api(path,options={}){const headers={'Content-Type':'application/json',...(options.headers||{})};if(options.method&&options.method!=='GET'&&csrf)headers['X-CSRF-Token']=csrf;return fetch(path,{...options,headers,credentials:'same-origin'})}
function navButton(id,side=false){const [name,icon]=modules[id];return `<button class="${side?'side-button':'nav-item'} ${screen===id?'active':''}" data-nav="${id}">${side?`<span>${icon}</span><span>${name}</span>`:`<span class="nav-icon">${icon}</span><span>${name==='Shopping lists'?'Lists':name}</span>`}</button>`}
function queuedItemTitle(operation){const candidates=[...items,...(shoppingData?.items||[]),...(dashboardData?.chores||[]),...(dashboardData?.overdue||[]),...(dashboardData?.unscheduled||[])];return candidates.find(item=>item.id===operation.itemId)?.title||'Household completion'}
function queuedOperationStatus(operation){if(queueOperationsInFlight.has(operation.key)||operation.status==='syncing')return 'Syncing now.';if(operation.status==='retrying')return 'Temporary server issue. A retry is scheduled.';if(operation.status==='reauth')return 'Sign in again to resume synchronization.';if(operation.status==='conflict'){const details={forbidden:'This profile can no longer complete this item.',missing:'This item no longer exists.',stale:'This item changed on another device.',invalid:'This completion needs to be submitted again online.'};return `${details[operation.outcome]||'This completion could not be applied.'} Cancel it, refresh the list, then try again.`}if(operation.status==='failed')return 'Automatic retries stopped. Cancel this request and try again while online.';return 'Waiting to sync when this device is online.'}
function queuedChangesView(){if(!me||!queuedOperations.length)return '';const count=queuedOperations.length;return `<section class="offline-queue card" aria-label="Pending household changes"><button class="secondary" type="button" data-queue-review aria-expanded="${queuePanelOpen}">Review pending changes (${count})</button>${queuePanelOpen?`<div class="offline-queue-panel"><p class="item-detail">These completion requests belong to your signed-in household and profile.</p>${queuedOperations.map(operation=>`<article class="offline-queue-row" data-queue-status="${esc(operation.status)}"><div><strong>${esc(queuedItemTitle(operation))}</strong><span class="item-detail">${esc(queuedOperationStatus(operation))}</span></div><button class="secondary" type="button" data-queue-cancel="${esc(operation.key)}" ${queueOperationsInFlight.has(operation.key)?'disabled':''}>${queueOperationsInFlight.has(operation.key)?'Syncing…':'Cancel queued completion'}</button></article>`).join('')}</div>`:''}</section>`}
function shell(content){return `<div class="shell"><aside class="side"><div class="side-brand"><img src="/logo.svg" alt=""><span>Household Six</span></div>${['today','calendar','tasks','meals','more'].map(x=>navButton(x,true)).join('')}<div class="side-spacer"></div><button class="side-button" data-action="theme">◐ <span>Appearance</span></button></aside><header class="topbar"><div class="brand"><img src="/logo.svg" alt=""><span>Household Six</span></div><div class="top-actions"><span class="connection ${offline?'offline':''}">${authState==='offline-authorized'?'Offline authorized · changes pending':'● Local & private'}</span><button class="theme" data-action="theme" aria-label="Toggle appearance">◐</button></div></header><main class="main">${message?`<div class="notice">${esc(message)}</div>`:''}${error?`<div class="notice error">${esc(error)}</div>`:''}${queuedChangesView()}${content}<p class="footer-note">Your household. Your hardware. Your data.</p></main><nav class="bottom-nav" aria-label="Main navigation">${['today','calendar','tasks','meals','more'].map(x=>navButton(x)).join('')}</nav>${!['shopping','calendar','calendar-form','chore-form','reward-form','rewards','meal-form','recipe-form','meals','recipes','six','inventory','inventory-form','announcement-form','announcements','habit-form','habits','allowance','budget','budget-bill-form','budget-goal-form','maintenance','maintenance-form','vehicles','vehicle-form','vehicle-service-form','documents','photos','devotional','emergency'].includes(screen)&&canCreateKind(screen==='tasks'?'task':screen==='events'?'event':screen)?'<button class="quick" data-action="add" aria-label="Add item">+</button>':''}${quickOpen?quickMenu():''}</div>`}
function memberChips(balances){return `<div class="member-row">${balances.map(m=>`<div class="member"><span class="avatar color-${avatarColor(m.color)}">${esc(m.display_name.slice(0,1).toUpperCase())}</span>${esc(m.display_name)}${` · ${m.points} pts`}</div>`).join('')}</div>`}
function avatarColor(color){return ({'#233C32':'forest','#78937D':'sage','#C69A5D':'gold','#54768C':'blue','#9B6B72':'rose','#7B6C9B':'violet'})[color]||'sage'}
function canCreateKind(kind){if(!me||me.role==='display')return false;if(['owner','admin','adult'].includes(me.role))return true;return me.role==='child'&&['task','shopping'].includes(kind)}
function quickMenu(){const choices=[['task','Task'],['chore','Chore'],['event','Calendar event'],['shopping','Shopping item'],['meal','Meal'],['inventory','Inventory item'],['recipe','Recipe'],['reward','Reward'],['announcement','Announcement']].filter(([kind])=>canCreateKind(kind === 'chore' ? 'event' : kind));return `<div class="quick-menu card" role="group" aria-label="Quick add">${choices.map(([kind,label])=>`<button class="quick-choice" data-new-kind="${kind}">${label}</button>`).join('')}</div>`}
function itemCard(item){const who=item.assigned_name||members.find(m=>m.id===item.assigned_to)?.display_name;const completable=['task','shopping'].includes(item.kind);const label={event:'Scheduled',meal:'Planned',inventory:'In stock',recipe:'Saved',reward:'Available',announcement:'Posted'}[item.kind]||'Saved';const control=me.role==='display'?`<span class="badge">${item.completed?'Done':'Read only'}</span>`:completable?`<button class="check ${item.completed?'done':''}" data-complete="${esc(item.id)}" aria-label="${item.completed?'Completed':'Complete'} ${esc(item.title)}">${item.completed?'✓':''}</button>`:`<span class="badge">${item.completed?'Done':label}</span>`;return `<article class="card row item-card ${item.completed?'completed':''}">${control}<div class="item-main"><div class="item-title">${esc(item.title)}</div><div class="item-detail">${esc(item.details||item.due_at||'')}${who?' · '+esc(who):''}</div></div>${item.value?`<span class="badge">⭐ ${item.value}</span>`:''}</article>`}
function moreView(){const tiles=['shopping','recipes','inventory','rewards','announcements',...(me.role === 'display' ? [] : ['photos','habits','allowance','devotional','documents','notifications']),...(['owner','admin','adult'].includes(me.role)?['budget','maintenance','vehicles','emergency']:[])];return `<div class="greeting"><div><div class="eyebrow">Your family toolkit</div><h1>More</h1><div class="subtle">Everything the household shares.</div></div></div><div class="more-grid">${tiles.map(id=>`<button class="card more-tile" data-nav="${id}"><span class="tile-icon">${modules[id][1]}</span><strong>${modules[id][0]}</strong><span class="item-detail">Open shared ${modules[id][0].toLowerCase()}</span></button>`).join('')}${['owner','admin','adult'].includes(me.role)?'<button class="card more-tile" data-nav="six"><span class="tile-icon">✦</span><strong>Six</strong><span class="item-detail">Local assistant</span></button>':''}<button class="card more-tile" data-nav="members"><span class="tile-icon">👨‍👩‍👧</span><strong>Members</strong><span class="item-detail">Household profiles</span></button><button class="card more-tile" data-nav="wall"><span class="tile-icon">▦</span><strong>Household display</strong><span class="item-detail">Clock and family schedule</span></button><button class="card more-tile" data-nav="settings"><span class="tile-icon">⚙️</span><strong>Settings</strong><span class="item-detail">Account and privacy</span></button></div>`}
function formView(kind){const label={task:'Task',event:'Calendar event',shopping:'Shopping item',meal:'Meal',inventory:'Inventory item',recipe:'Recipe',reward:'Reward',announcement:'Announcement'}[kind]||'Item';return `<div class="greeting"><div><div class="eyebrow">${esc(me.household)}</div><h1>Add ${label.toLowerCase()}</h1><div class="subtle">Your change is saved to your household server.</div></div></div><form class="card form-card form" id="item-form"><label class="field">Title<input name="title" maxlength="120" required autofocus placeholder="${kind==='shopping'?'e.g. Milk':'What would you like to add?'}"></label><label class="field">Notes<textarea name="details" maxlength="1000" placeholder="Add a helpful note (optional)"></textarea></label>${['task','event','meal','inventory'].includes(kind)?`<label class="field">${kind==='event'?'Date and time':'Date'}<input name="dueAt" type="${kind==='event'?'datetime-local':'date'}"></label>`:''}${kind==='task'&&me.role!=='child'?`<label class="field">Assign to<select name="assignedTo"><option value="">Anyone</option>${members.map(m=>`<option value="${esc(m.id)}">${esc(m.display_name)}</option>`).join('')}</select></label><label class="field">Points for completion<input type="number" name="points" min="0" max="10000" value="0"></label>`:''}<div class="actions"><button class="primary" type="submit">Save ${label.toLowerCase()}</button><button class="secondary" type="button" data-nav="${kind==='event'?'calendar':kind==='task'?'tasks':'more'}">Cancel</button></div></form>`}
function avatarChoices(selected='person'){const options={person:'Person',fox:'Fox',bear:'Bear',rabbit:'Rabbit',sun:'Sun',leaf:'Leaf',star:'Star'};return Object.entries(options).map(([id,label])=>`<option value="${id}" ${id===selected?'selected':''}>${label}</option>`).join('')}
function memberProfileForm(member){return `<form class="card form" data-profile-id="${esc(member.id)}"><label class="field">Name<input name="displayName" maxlength="70" value="${esc(member.display_name)}" required></label><label class="field">Member color<select name="color">${[['#78937D','Sage'],['#233C32','Forest'],['#C69A5D','Gold'],['#54768C','Blue'],['#9B6B72','Rose'],['#7B6C9B','Violet']].map(([value,label])=>`<option value="${value}" ${member.color===value?'selected':''}>${label}</option>`).join('')}</select></label><label class="field">Avatar<select name="avatar">${avatarChoices(member.avatar_key)}</select></label><button class="secondary">Save profile</button></form>`}
function memberSessionsPanel(member){const sessions=memberSessionsData[member.id];return `<details data-panel="member-sessions-${esc(member.id)}"><summary>Device sessions</summary><button class="secondary" type="button" data-member-sessions="${esc(member.id)}">Load active sessions</button>${Array.isArray(sessions)?sessions.length?`<div class="list">${sessions.map(session=>`<article class="card row"><div class="item-main"><strong>${esc(session.deviceName)}${session.current?' · This device':''}</strong><div class="item-detail">Started ${esc(session.createdAt.slice(0,16))} · Expires ${esc(session.expiresAt.slice(0,10))}</div></div><button class="secondary" data-session-revoke="${esc(session.id)}">Revoke</button></article>`).join('')}</div>`:'<p class="empty">No active sessions found.</p>':''}</details>`}
function memberView() {
  const admin = ['owner', 'admin'].includes(me.role);
  const adult = ['owner', 'admin', 'adult'].includes(me.role);
  const manage = member => member.id !== me.id && member.role !== 'owner'
    && (me.role === 'owner' || ['adult', 'child', 'display'].includes(member.role));
  const cards = members.map(member => {
    const icon = member.avatar_key === 'person' ? esc(member.display_name[0])
      : ({ fox: '🦊', bear: '🐻', rabbit: '🐰', sun: '☀️', leaf: '🍃', star: '⭐' }[member.avatar_key] || esc(member.display_name[0]));
    const canSwitch = adult && member.managed_profile && member.role === 'child' && !member.disabled_at;
    return `<article class="card domain-row"><div class="row"><span class="avatar color-${avatarColor(member.color)}">${icon}</span><div class="item-main"><div class="item-title">${esc(member.display_name)} ${member.disabled_at ? '<span class="badge">Disabled</span>' : ''}</div><div class="item-detail">${esc(member.role)}${member.managed_profile ? ' · Managed profile' : ''}</div></div></div>
      <details data-panel="member-profile-${esc(member.id)}"><summary>Edit profile</summary>${member.id === me.id || admin && manage(member) ? memberProfileForm(member) : '<p class="item-detail">Only you or an authorized household administrator can edit this profile.</p>'}</details>
      ${canSwitch ? `<form class="card form profile-switch-form" data-switch-profile="${esc(member.id)}"><label class="field">Parent PIN<input name="pin" type="password" inputmode="numeric" pattern="[0-9]{6,12}" minlength="6" maxlength="12" autocomplete="off" required></label><button class="secondary">Switch to ${esc(member.display_name)}</button></form>` : ''}
      ${manage(member) ? `<div class="actions"><button type="button" class="secondary" data-account-status="${esc(member.id)}" data-active="${member.disabled_at ? 'false' : 'true'}">${member.disabled_at ? 'Reactivate account' : 'Disable account'}</button></div><details data-panel="member-reset-${esc(member.id)}"><summary>Reset password</summary><form class="card form" data-member-reset="${esc(member.id)}"><label class="field">New password<input name="newPassword" type="password" minlength="12" maxlength="200" autocomplete="new-password" required></label><button class="secondary">Reset password and sign out devices</button></form></details>${memberSessionsPanel(member)}` : ''}
    </article>`;
  }).join('');
  const parentSwitch = me.canReturnToParent ? `<section class="card form"><h2>Return to adult profile</h2><p class="item-detail">Enter the parent PIN to leave this managed child profile.</p><form class="form" data-switch-profile="return"><label class="field">Parent PIN<input name="pin" type="password" inputmode="numeric" pattern="[0-9]{6,12}" minlength="6" maxlength="12" autocomplete="off" required></label><button class="primary">Switch back to adult</button></form></section>` : '';
  const parentPin = adult ? `<section class="card form"><h2>Parent PIN</h2><p class="item-detail">${parentPinConfigured ? 'A parent PIN is set.' : 'Set a numeric PIN before switching to a managed child profile.'} Use 6–12 digits. Five incorrect tries pause profile switching for 15 minutes.</p><form id="parent-pin-form" class="form"><label class="field">${parentPinConfigured ? 'Set or replace PIN' : 'New PIN'}<input name="pin" type="password" inputmode="numeric" pattern="[0-9]{6,12}" minlength="6" maxlength="12" autocomplete="new-password" required></label><button class="secondary">${parentPinConfigured ? 'Update parent PIN' : 'Set parent PIN'}</button></form></section>` : '';
  const managedChild = admin ? `<section class="card form"><h2>Create a managed child profile</h2><p class="item-detail">Managed profiles do not have a password login. Switch into one with the parent PIN.</p><form id="managed-child-form" class="form"><label class="field">Child's name<input name="displayName" maxlength="70" required></label><label class="field">Member color<select name="color"><option value="#78937D">Sage</option><option value="#233C32">Forest</option><option value="#C69A5D">Gold</option><option value="#54768C">Blue</option><option value="#9B6B72">Rose</option><option value="#7B6C9B">Violet</option></select></label><label class="field">Avatar<select name="avatar">${avatarChoices()}</select></label><button class="secondary">Create managed profile</button></form></section>` : '';
  const invites = admin ? `<section class="card form"><h2>Local invitations</h2><p class="item-detail">Create a one-time code to share privately with a household member. Codes expire after seven days and cannot grant administrator access.</p><form id="invitation-form" class="form"><label class="field">Role<select name="role"><option value="adult">Adult</option><option value="child">Child with sign-in</option><option value="display">Read-only display</option></select></label><button class="secondary">Create invitation code</button></form>${invitationCode ? `<div class="notice"><strong>Share this code once</strong><p class="secret-invite-code">${esc(invitationCode)}</p><button class="secondary" type="button" data-copy-invitation>Copy code</button></div>` : ''}<div class="list">${invitationData.length ? invitationData.map(invite => `<article class="card row"><div class="item-main"><strong>${esc(invite.role)} · ${esc(invite.status)}</strong><div class="item-detail">Expires ${esc(invite.expiresAt.slice(0, 16))}</div></div>${invite.status === 'active' ? `<button class="secondary" data-invitation-revoke="${esc(invite.id)}">Revoke</button>` : ''}</article>`).join('') : '<p class="empty">No household invitations yet.</p>'}</div></section>` : '';
  const addMember = admin ? `<section class="card form"><h2>Add a member with sign-in</h2><form id="member-form" class="form"><label class="field">Name<input name="displayName" required></label><label class="field">Username<input name="username" minlength="3" required></label><label class="field">Role<select name="role">${(me.role === 'owner' ? ['admin', 'adult', 'child', 'display'] : ['adult', 'child', 'display']).map(role => `<option value="${role}">${role === 'admin' ? 'Administrator' : role === 'child' ? 'Child with sign-in' : role === 'display' ? 'Read-only display' : 'Adult'}</option>`).join('')}</select></label><label class="field">Member color<select name="color"><option value="#78937D">Sage</option><option value="#233C32">Forest</option><option value="#C69A5D">Gold</option><option value="#54768C">Blue</option><option value="#9B6B72">Rose</option><option value="#7B6C9B">Violet</option></select></label><label class="field">Password (12+ characters)<input name="password" type="password" minlength="12" autocomplete="new-password" required></label><button class="primary">Add household member</button></form></section>` : '';
  return `<div class="greeting"><div><div class="eyebrow">Household profiles</div><h1>Members</h1><div class="subtle">Profiles stay inside this household.</div></div></div>${parentSwitch}<div class="list">${cards || '<p class="empty">No household members found.</p>'}</div>${parentPin}${managedChild}${invites}${addMember}`;
}
function offlineAccessSettings(){
  if(me.role==='display')return `<section class="card form"><h2>Trusted-device offline access</h2><p class="item-detail">Read-only display profiles cannot enroll for offline household access.</p></section>`;
  const status=trustedOfflineInfo?`<p class="item-detail">This personal device can unlock an encrypted household snapshot.</p><p class="item-detail">Expires ${esc(new Date(trustedOfflineInfo.expiresAt).toLocaleString())}.</p><button class="secondary" type="button" data-action="forget-offline">Forget encrypted offline data</button>`:`<p class="item-detail">Offline household records are off in this browser.</p>`;
  return `<section class="card form"><h2>Trusted-device offline access</h2>${status}<p class="item-detail">Opt in only on a personal device. The encrypted snapshot includes shopping lists, calendar events, chores, and planned meals for offline viewing. Financial records, emergency information, medical notes, private documents, photos, and recipes are never included. Your offline passphrase is kept only in memory while you enroll or unlock.</p><form id="offline-vault-form" class="form"><label class="checkbox-field"><input type="checkbox" name="personalDevice" required> This is my personal device, and I understand its browser storage can be read by someone with full access to an unlocked device.</label><label class="field">Offline passphrase<input type="password" name="passphrase" minlength="12" maxlength="200" autocomplete="new-password" required><span class="item-detail">Use at least 12 characters. You will need it each time you unlock.</span></label><label class="field">Confirm offline passphrase<input type="password" name="passphraseConfirm" minlength="12" maxlength="200" autocomplete="new-password" required></label><label class="field">Keep the snapshot for<select name="expiryDays"><option value="7">7 days</option><option value="14">14 days</option><option value="30">30 days</option></select></label><button class="primary">Save offline access</button></form><p class="item-detail">Offline snapshots do not sign you into the server and cannot make changes. Server-side session revocation or account disabling takes effect in this browser when it reconnects.</p></section>`;
}
function updateTodayOrderButtons(list){
  const rows=[...list.querySelectorAll('[data-today-order]')];
  rows.forEach((row,index)=>{
    for(const button of row.querySelectorAll('[data-today-move]')){
      button.disabled=button.dataset.todayMove==='up'?index===0:index===rows.length-1;
    }
  });
}
function settingsView(){
  if(settingsLoading)return `<div class="greeting"><div><div class="eyebrow">Account</div><h1>Settings</h1></div></div><section class="card" role="status">Loading current household settings…</section>`;
  if(settingsLoadFailed)return `<div class="greeting"><div><div class="eyebrow">Account</div><h1>Settings</h1></div></div><section class="card"><p>Current settings could not be loaded, so edits are paused.</p><button class="secondary" type="button" data-settings-retry>Retry</button></section>`;
  const visible=new Set(dashboardPreferences?.visibleSections||TODAY_SECTIONS);
  const sectionOrder=dashboardPreferences?.sectionOrder||TODAY_SECTIONS;
  const todaySectionControls=`<ol class="today-section-order" aria-label="Today dashboard section order">${sectionOrder.map((id,index)=>{const label=TODAY_SECTION_OPTIONS.find(([key])=>key===id)?.[1]||id;return `<li data-today-order="${esc(id)}"><label class="checkbox-field"><input type="checkbox" name="visibleSections" value="${esc(id)}" ${visible.has(id)?'checked':''}> ${esc(label)}</label><div class="today-order-actions"><button class="secondary" type="button" data-today-move="up" aria-label="Move ${esc(label)} up" ${index===0?'disabled':''}>↑</button><button class="secondary" type="button" data-today-move="down" aria-label="Move ${esc(label)} down" ${index===sectionOrder.length-1?'disabled':''}>↓</button></div></li>`}).join('')}</ol>`;
  const display=wallDisplayPreferences||{enabledWidgets:['appointments','chores','meals','announcements'],showClock:true,showCalendar:true,screensaverEnabled:true,displayStart:null,displayEnd:null,quietStart:null,quietEnd:null,version:0};
  const displayAdmin=['owner','admin','adult'].includes(me.role);
  const passwordForm=me.managedProfile?'':`<form id="password-form" class="form"><div class="section-head"><h2>Change password</h2></div><label class="field">Current password<input type="password" name="currentPassword" required autocomplete="current-password"></label><label class="field">New password<input type="password" name="newPassword" minlength="12" required autocomplete="new-password"></label><button class="primary">Update password</button></form>`;
  const ownSessions=['owner','admin','adult','child'].includes(me.role);
  const widgets=[['appointments','Appointments'],['chores','Chores'],['meals','Meals'],['announcements','Pinned announcements'],['photos','Family photos']];
  const wallSettings=displayAdmin?`<form id="wall-display-preferences-form" class="card form"><h2>Household display</h2>
    <p class="item-detail">Choose what appears on the shared display. Time ranges use ${esc(me.timezone)}. During quiet hours or outside display hours, the display shows only the selected clock and calendar overlays.</p>
    <fieldset class="form"><legend>Dashboard widgets</legend>${widgets.map(([id,label])=>`<label class="checkbox-field"><input type="checkbox" name="enabledWidgets" value="${esc(id)}" ${(display.enabledWidgets||[]).includes(id)?'checked':''}> ${label}</label>`).join('')}</fieldset>
    <label class="checkbox-field"><input type="checkbox" name="showClock" ${display.showClock?'checked':''}> Show clock</label>
    <label class="checkbox-field"><input type="checkbox" name="showCalendar" ${display.showCalendar?'checked':''}> Show calendar date</label>
    <label class="checkbox-field"><input type="checkbox" name="screensaverEnabled" ${display.screensaverEnabled?'checked':''}> Show clock screensaver when paused</label>
    <fieldset class="form"><legend>Display hours</legend><div class="form-grid"><label class="field">Start<input type="time" name="displayStart" value="${esc(display.displayStart||'')}"></label><label class="field">End<input type="time" name="displayEnd" value="${esc(display.displayEnd||'')}"></label></div><p class="item-detail">Leave both blank to show the dashboard all day. Overnight ranges are supported.</p></fieldset>
    <fieldset class="form"><legend>Quiet hours</legend><div class="form-grid"><label class="field">Start<input type="time" name="quietStart" value="${esc(display.quietStart||'')}"></label><label class="field">End<input type="time" name="quietEnd" value="${esc(display.quietEnd||'')}"></label></div><p class="item-detail">Leave both blank for no quiet hours. Quiet hours show only the screensaver.</p></fieldset>
    <div class="actions"><button class="primary">Save display settings</button></div></form>`:'';
  const sessionsPanel=ownSessions?`<div class="section-head"><h2>Active sessions</h2></div><div class="list">${sessionsData?.length?sessionsData.map(session=>`<article class="card row"><div class="item-main"><strong>${esc(session.deviceName)}${session.current?' · This device':''}</strong><div class="item-detail">Started ${esc(session.createdAt.slice(0,16))} · Expires ${esc(session.expiresAt.slice(0,10))}</div></div><button class="secondary" data-session-revoke="${esc(session.id)}">Revoke</button></article>`).join(''):'<p class="empty">No active sessions found.</p>'}</div>`:'';
  return `<div class="greeting"><div><div class="eyebrow">Account</div><h1>Settings</h1><div class="subtle">Signed in as ${esc(me.displayName)} (${esc(me.role)}).</div></div></div><div class="card form"><div><strong>${esc(me.household)}</strong><div class="item-detail">Timezone: ${esc(me.timezone)}</div></div><label class="field">Appearance<select id="theme-select"><option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option></select></label><details><summary>My profile</summary>${memberProfileForm({id:me.id,display_name:me.displayName,color:me.color,avatar_key:me.avatar||'person'})}</details>${passwordForm}<button class="secondary" data-action="logout">Sign out</button><div class="item-detail">Your local household server holds your account and family data. No analytics or cloud account is used.</div></div>${offlineAccessSettings()}<form id="today-preferences-form" class="card form"><h2>Today dashboard sections</h2><p class="item-detail">Choose which sections appear on Today and arrange them in the order you prefer. This preference is saved to your profile and follows you across devices.</p><fieldset class="form"><legend>Sections, from first to last</legend>${todaySectionControls}</fieldset><div class="actions"><button class="primary">Save sections</button><button class="secondary" type="button" data-restore-today>Restore defaults</button></div></form>${wallSettings}${sessionsPanel}`
}
function recipeDisplayPreferencesForMember(memberId) {
  return Object.fromEntries((recipeData || []).flatMap(recipe => {
    const preference = recipeDisplayPreferences.get(`${memberId}:${recipe.id}`);
    return preference ? [[recipe.id, preference]] : [];
  }));
}

function render(){if(offlineVaultMode){renderTrustedOffline();return}if(!me){renderAuth();return}
  if (screen === 'wall') {
    renderedScreen = 'wall';
    const next = wallView(dashboardData, announcementData, me.household, me.timezone, new Date(), wallPhotoData);
    if (next !== renderedMarkup) {
      clearInterval(wallSlideshowTimer);
      wallSlideshowTimer = null;
      app.innerHTML = next;
      const stage = app.querySelector('.wall-photo-stage');
      if (stage) wallSlideshowTimer = startPhotoSlideshow(stage,
        Number(stage.dataset.photoInterval), stage.dataset.photoOrder);
    }
    renderedMarkup = next;
    return;
  }
  const expanded = renderedScreen === screen
    ? new Set([...app.querySelectorAll('details[data-panel][open]')].map(panel => panel.dataset.panel))
    : new Set();
  renderedScreen = screen;
  let content=screen==='today'?dashboardView(dashboardData, me.household, canCreateKind('task'),
    entry => entry.choreId ? choreCard(entry, me.role !== 'display', choreStepSaving) : itemCard(entry), memberChips):screen==='calendar'?calendarView(calendarData, calendarState, members, canCreateKind('event'), {
      enabled: calendarSubscriptionsEnabled, subscriptions: calendarSubscriptionData?.subscriptions || [],
      icsEnabled: calendarSubscriptionData?.icsEnabled, caldavEnabled: calendarSubscriptionData?.caldavEnabled,
      caldavBidirectionalEnabled: calendarSubscriptionData?.caldavBidirectionalEnabled,
      googleEnabled: calendarSubscriptionData?.googleEnabled, microsoftEnabled: calendarSubscriptionData?.microsoftEnabled,
      conflicts: calendarConflictData,
      conflictsBusy: calendarConflictBusy,
      providers: calendarSubscriptionData?.providers || [], providerCalendars: calendarProviderCalendars,
      providerBusy: calendarProviderBusy,
      saving: calendarSubscriptionSaving, busyId: calendarSubscriptionBusy,
    })
  :screen==='calendar-form'?calendarForm(calendarDraft, members, calendarState.anchor, calendarOccurrence, calendarAllDay, calendarData?.calendars || [], calendarState.calendarId):screen==='tasks'?choresView(choreData, choreDay, householdDate(me.timezone), me.role, items, itemCard, choreStepSaving, routineOrderEditing, domainSaving, {historySearch:choreHistorySearch,members})
  :screen==='chore-form'?choreForm(domainDraft, members, householdDate(me.timezone))
  :screen==='reward-form'?rewardForm(domainDraft):screen==='meals'?mealView(mealData, canCreateKind('meal'), groceryList):screen==='more'?moreView():screen==='six'?sixView(sixData,members,domainSaving):screen==='members'?memberView():screen==='settings'?settingsView():screen==='shopping'?shoppingView(shoppingData, {
  canEdit: canCreateKind('shopping'), canCreateList: ['owner', 'admin', 'adult'].includes(me.role),
  mode: shoppingMode, editing: editingShoppingItem,
}):screen==='recipes'?recipesView(recipeData, canCreateKind('recipe'), me.role, recipeQuery, recipeTag, recipeDisplayPreferencesForMember(me.id)):screen==='inventory'?inventoryView(inventoryData, inventoryLocation, canCreateKind('inventory'), inventoryHistorySearch):screen==='rewards'?rewardsView(rewardData, me.role, me.id)
  :screen==='inventory-form'?inventoryForm(domainDraft, inventoryLocation)
  :screen==='meal-form'?mealForm(domainDraft, recipeData || [], mealDate || householdDate(me.timezone))
  :screen==='recipe-form'?recipeForm(domainDraft):screen==='announcements'?announcementsView(announcementData,me.role,showExpired,members)
  :screen==='announcement-form'?announcementForm(domainDraft,members)
  :screen==='habits'?habitsView(habitsData)
  :screen==='habit-form'?habitForm(domainDraft, members, canCreateKind('reward'), me.id, habitsData?.date)
  :screen==='allowance'?allowanceView(allowanceData, canCreateKind('reward'), householdDate(me.timezone)):screen==='maintenance'?maintenanceView(propertyCareData,members,['owner','admin','adult'].includes(me.role),maintenanceHistorySearch)
  :screen==='budget'?budgetView(budgetData ? { ...budgetData, archiveSearch: budgetArchiveSearch } : budgetData)
  :screen==='devotional'?devotionalView(devotionalData,me.role,me.id,householdDate(me.timezone))
  :screen==='emergency'?emergencyView(emergencyData,['owner','admin','adult'].includes(me.role))
  :screen==='documents'?documentsView(documentData,documentTargets,['owner','admin','adult'].includes(me.role),documentQuery,documentCategory)
  :screen==='photos'?photosView(photoData,['owner','admin','adult'].includes(me.role),photoQuery,photoAlbum,photoFavoritesOnly)
  :screen==='notifications'?notificationsView(notificationsData,me.role,members,me.id,reminderEditingId)
  :screen==='maintenance-form'?maintenanceForm(domainDraft,members,propertyCareData?.templates)
  :screen==='maintenance-complete-form'?maintenanceCompleteForm(domainDraft,householdDate(me.timezone))
  :screen==='vehicles'?vehiclesView(propertyCareData,['owner','admin','adult'].includes(me.role),vehicleHistorySearch)
  :screen==='vehicle-form'?vehicleForm(domainDraft)
  :screen==='vehicle-service-form'?vehicleServiceForm(domainDraft?.vehicle,domainDraft?.service,domainDraft?.serviceKind)
  :screen.startsWith('new:')?formView(screen.slice(4)):'';
const next = shell(content);
if (next === renderedMarkup) return;
renderedMarkup = next;
app.innerHTML = next;
for (const panel of app.querySelectorAll('details[data-panel]')) {
  if (expanded.has(panel.dataset.panel)) panel.open = true;
}
const themeSelect=$('#theme-select');if(themeSelect)themeSelect.value=localStorage.getItem('hs-theme')||'system';}
function renderAuth(setup=false){
  renderedMarkup=null;
  app.innerHTML=`<main class="auth"><section class="card auth-card"><div class="auth-brand"><img src="/logo.svg" alt=""><div><h1>Household Six</h1><p>Your household. Your hardware. Your data.</p></div></div>${error?`<div class="notice error">${esc(error)}</div>`:''}<form class="form" id="auth-form">${setup?`<label class="field">Household name<input name="household" required maxlength="70" placeholder="The Johnson Family"></label><label class="field">Your name<input name="displayName" required maxlength="70"></label>`:''}<label class="field">Username<input name="username" required minlength="3" autocomplete="username"></label><label class="field">Password<input name="password" type="password" required minlength="${setup?12:1}" autocomplete="${setup?'new-password':'current-password'}">${setup?'<span class="item-detail">Use at least 12 characters. This account is the local owner.</span>':''}</label><button class="primary">${setup?'Create household':'Sign in'}</button></form>${setup?'':`<details class="card invitation-claim"><summary>Accept a household invitation</summary><p class="item-detail">Enter the one-time code shared by a household owner or administrator.</p><form class="form" id="invite-claim-form"><label class="field">Invitation code<input name="code" autocomplete="off" required></label><label class="field">Your name<input name="displayName" maxlength="70" required></label><label class="field">Username<input name="username" minlength="3" maxlength="40" autocomplete="username" required></label><label class="field">Password<input name="password" type="password" minlength="12" maxlength="200" autocomplete="new-password" required></label><button class="secondary">Accept invitation</button></form></details>`}<p class="footer-note">Stored on your household server. No account with an outside service is needed.</p></section></main>`;
  $('#auth-form').addEventListener('submit',authSubmit);
  $('#invite-claim-form')?.addEventListener('submit',invitationClaimSubmit);
}
function offlineRows(records, field='title'){
  return records.length?`<div class="list">${records.map(record=>`<article class="card domain-row"><strong>${esc(record[field]||'')}</strong>${record.date||record.start||record.day?`<div class="item-detail">${esc(record.date||record.start||record.day)}${record.slot?' · '+esc(record.slot):''}</div>`:''}${record.quantity?`<div class="item-detail">${esc(record.quantity)}${record.category?' · '+esc(record.category):''}</div>`:''}${record.memberName?`<div class="item-detail">${esc(record.memberName)}</div>`:''}</article>`).join('')}</div>`:'<p class="empty">Nothing in this offline snapshot.</p>';
}
function renderOfflineUnlock(){
  renderedMarkup=null;
  app.innerHTML=`<main class="auth"><section class="card auth-card"><div class="auth-brand"><img src="/logo.svg" alt=""><div><h1>Unlock offline household</h1><p>Your household. Your hardware. Your data.</p></div></div>${offlineUnlockError?`<div class="notice error" role="alert">${esc(offlineUnlockError)}</div>`:''}<p class="item-detail">This personal device has one encrypted snapshot. Enter its offline passphrase to view shopping, calendar, chores, and planned meals. This does not sign you into the household server.</p><form id="offline-unlock-form" class="form"><label class="field">Offline passphrase<input type="password" name="passphrase" autocomplete="current-password" required autofocus></label><button class="primary">Unlock offline household</button></form><p class="item-detail">The snapshot expires automatically. Server-side account or session changes can be checked when this device reconnects.</p></section></main>`;
}
function offlineRowsFor(screenName){
  const records=offlineSnapshot.records;
  if(screenName==='offline-calendar')return `<div class="greeting"><div><div class="eyebrow">Offline snapshot</div><h1>Calendar</h1><div class="subtle">Read-only events for the saved 61-day window.</div></div></div>${offlineRows(records.calendar,'title')}`;
  if(screenName==='offline-chores')return `<div class="greeting"><div><div class="eyebrow">Offline snapshot</div><h1>Chores</h1><div class="subtle">Read-only household chores and tasks.</div></div></div>${offlineRows(records.chores,'title')}`;
  if(screenName==='offline-meals')return `<div class="greeting"><div><div class="eyebrow">Offline snapshot</div><h1>Planned meals</h1><div class="subtle">Recipes and grocery suggestions are not stored.</div></div></div>${offlineRows(records.meals,'title')}`;
  if(screenName==='offline-shopping'){
    const grouped=records.shoppingLists.map(list=>`<section class="card"><h2>${esc(list.name)}</h2>${offlineRows(records.shoppingItems.filter(item=>item.listId===list.id),'title')}</section>`).join('');
    return `<div class="greeting"><div><div class="eyebrow">Offline snapshot</div><h1>Shopping lists</h1><div class="subtle">Read-only. Changes require signing in online.</div></div></div>${grouped||'<p class="empty">No shopping lists in this snapshot.</p>'}`;
  }
  return `<div class="greeting"><div><div class="eyebrow">Offline snapshot</div><h1>Offline household</h1><div class="subtle">${esc(offlineSnapshot.identity.household)} · ${esc(offlineSnapshot.identity.displayName)}</div></div></div><section class="card"><p>Read-only access is unlocked until ${esc(new Date(offlineSnapshot.expiresAt).toLocaleString())}.</p><p class="item-detail">Browser storage is not strong protection from someone with full access to an unlocked device. This snapshot contains only the four approved household views.</p></section><div class="more-grid">${[['offline-calendar','Calendar',records.calendar.length],['offline-chores','Chores',records.chores.length],['offline-meals','Meals',records.meals.length],['offline-shopping','Shopping',records.shoppingItems.length]].map(([id,label,count])=>`<button class="card more-tile" data-offline-screen="${id}"><span class="tile-icon">▦</span><strong>${label}</strong><span class="item-detail">${count} saved records</span></button>`).join('')}</div>`;
}
function renderTrustedOffline(){
  if(!offlineSnapshot){renderOfflineUnlock();return}
  const nav=[['offline-home','Home'],['offline-calendar','Calendar'],['offline-chores','Chores'],['offline-meals','Meals'],['offline-shopping','Shopping']];
  const current=nav.some(([id])=>id===screen)?screen:'offline-home';
  const buttons=nav.map(([id,label])=>`<button class="nav-item ${current===id?'active':''}" data-offline-screen="${id}">${label}</button>`).join('');
  const side=nav.map(([id,label])=>`<button class="side-button ${current===id?'active':''}" data-offline-screen="${id}"><span>▦</span><span>${label}</span></button>`).join('');
  const content=offlineRowsFor(current);
  const next=`<div class="shell offline-vault-shell"><aside class="side"><div class="side-brand"><img src="/logo.svg" alt=""><span>Household Six</span></div>${side}</aside><header class="topbar"><div class="brand"><img src="/logo.svg" alt=""><span>Household Six</span></div><div class="top-actions"><span class="connection offline" aria-label="Offline snapshot, read only">Offline</span><button class="secondary" data-action="lock-offline" aria-label="Lock offline access">Lock</button></div></header><main class="main">${content}<p class="footer-note">Your household. Your hardware. Your data.</p></main><nav class="bottom-nav" aria-label="Offline household navigation">${buttons}<button class="nav-item" data-action="lock-offline">Lock</button></nav></div>`;
  if(next!==renderedMarkup){renderedMarkup=next;app.innerHTML=next}
}
function clearOfflineSnapshotMemory(){if(offlineLockTimer)clearTimeout(offlineLockTimer);offlineLockTimer=null;offlineSnapshot=null;offlineVaultMode=false;offlineUnlockError='';trustedOfflineInfo=null}
async function discardTrustedOffline(identity){
  try{await clearTrustedSnapshot()}catch{}
  if(identity?.id&&identity?.householdId)try{await clearQueued(identity.householdId,identity.id)}catch{}
  clearLegacyCaches();resetPrivateViews();clearOfflineSnapshotMemory();me=null;csrf='';members=[];items=[];
}
function lockOfflineSnapshot(){if(offlineLockTimer)clearTimeout(offlineLockTimer);offlineLockTimer=null;offlineSnapshot=null;me=null;csrf='';screen='offline-home';offlineUnlockError='';renderTrustedOffline()}
function extendOfflineLock(){if(!offlineVaultMode||!offlineSnapshot)return;if(offlineLockTimer)clearTimeout(offlineLockTimer);offlineLockTimer=setTimeout(lockOfflineSnapshot,15*60*1000)}
async function trustedSessionMatches(identity){
  try{
    const response=await api('/api/me');
    if(!response.ok)return response.status===401?false:null;
    const active=await response.json().catch(()=>null);
    return active?.user?.id===identity.id&&active.user.householdId===identity.householdId
      &&active.user.role===identity.role;
  }catch{return null}
}
async function revalidateTrustedOfflineSession(){
  if(!offlineVaultMode||!offlineSnapshot)return;
  if(await trustedSessionMatches(offlineSnapshot.identity)!==false)return;
  await discardTrustedOffline(offlineSnapshot.identity);
  error='The household session could not be verified. Sign in online to enroll offline access again.';
  renderAuth(false);
}
function setOfflineSnapshot(payload,expiresAt){
  offlineSnapshot={identity:payload.identity,records:payload.records,expiresAt};
  me={...payload.identity};
  offlineVaultMode=true;offlineUnlockError='';screen='offline-home';extendOfflineLock();renderTrustedOffline();
}
async function trustedOfflineRecords(){
  const householdDateToday=householdDate(me.timezone);
  const get=async path=>{const response=await api(path);if(!response.ok)throw Error('Could not prepare offline records.');return response.json()};
  const calendarStart=shiftDay(householdDateToday,-30),calendarEnd=shiftDay(householdDateToday,31);
  const [calendar,taskData,shoppingDefault,...choreAndMealData]=await Promise.all([
    get(`/api/calendar?from=${encodeURIComponent(calendarStart)}&to=${encodeURIComponent(calendarEnd)}`),
    get('/api/items?kind=task'),get('/api/shopping?list=default'),
    ...Array.from({length:8},(_,offset)=>get(`/api/chores?date=${encodeURIComponent(shiftDay(householdDateToday,offset))}`)),
    get(`/api/meals?date=${encodeURIComponent(householdDateToday)}`),
    get(`/api/meals?date=${encodeURIComponent(shiftDay(householdDateToday,7))}`),
  ]);
  const chores=choreAndMealData.slice(0,8).flatMap(data=>data.scheduled||[]).map(item=>({
    id:item.id,title:item.title,date:item.date,routine:item.routine,status:item.status,memberName:item.memberName||'',
  }));
  const mealsByDay=choreAndMealData.slice(8,10).flatMap(data=>data.meals||[]);
  const mealMap=new Map();
  for(const meal of mealsByDay)mealMap.set(`${meal.id}:${meal.day}`,{id:meal.id,title:meal.recipe_title||meal.title,
    day:meal.day,slot:meal.slot});
  const lists=shoppingDefault.lists||[{id:'default',name:'Groceries'}];
  const shoppingResults=await Promise.all(lists.filter(list=>list.id!=='default')
    .map(list=>get(`/api/shopping?list=${encodeURIComponent(list.id)}`)));
  const shoppingResponses=[shoppingDefault,...shoppingResults];
  const shoppingItems=shoppingResponses.flatMap(data=>data.items||[]).map(item=>({id:item.id,title:item.title,
    quantity:item.quantity||'',category:item.category||'',completed:!!item.completed,
    listId:item.shopping_list_id||'default'}));
  const records={
    calendar:(calendar.events||[]).filter(event=>event.title).map(event=>({id:event.id,title:event.title,
      start:event.occurrenceStart||event.start||'',end:event.occurrenceEnd||event.end||'',
      category:event.category||'general',calendarName:event.calendarName||event.calendar_name||''})),
    chores:[...chores,...(taskData.items||[]).map(item=>({id:item.id,title:item.title,date:item.due_at||'',
      status:item.completed?'done':'open'}))],
    meals:[...mealMap.values()],
    shoppingLists:lists.map(list=>({id:list.id,name:list.name})),
    shoppingItems,
  };
  return records;
}
app.addEventListener('submit',async event=>{
  const form=event.target;
  if(form.id==='offline-unlock-form'){
    event.preventDefault();
    try{const unlocked=await unlockTrustedSnapshot(new FormData(form).get('passphrase'));
      if(navigator.onLine&&await trustedSessionMatches(unlocked.payload.identity)===false){
        await discardTrustedOffline(unlocked.payload.identity);
        error='The household session could not be verified. Sign in online to enroll offline access again.';
        renderAuth(false);return;
      }
      setOfflineSnapshot(unlocked.payload,unlocked.expiresAt);
    }catch{offlineUnlockError='Could not unlock this offline snapshot.';renderOfflineUnlock()}
    return;
  }
  if(form.id!=='offline-vault-form')return;
  event.preventDefault();document.activeElement?.blur();
  const fields=new FormData(form),passphrase=String(fields.get('passphrase')||'');
  if(!fields.has('personalDevice')){error='Confirm that this is your personal device before enabling offline access.';render();return}
  if(passphrase!==String(fields.get('passphraseConfirm')||'')){error='The offline passphrases do not match.';render();return}
  if(!me?.householdId||me.role==='display'){error='This profile cannot enable offline access.';render();return}
  try{
    error='';message='Preparing the approved offline household views…';render();
    const records=await trustedOfflineRecords();
    const identity={id:me.id,householdId:me.householdId,role:me.role,displayName:me.displayName,
      household:me.household,timezone:me.timezone,color:me.color,avatar:me.avatar};
    const saved=await saveTrustedSnapshot(passphrase,identity,records,Number(fields.get('expiryDays')));
    trustedOfflineInfo={expiresAt:saved.expiresAt};
    message='This personal device can unlock an encrypted household snapshot.';error='';form.reset();render();
  }catch(err){error=err.message||'Offline access could not be saved.';message='';render()}
});
app.addEventListener('click',async event=>{
  const control=event.target.closest('[data-offline-screen]');
  if(control&&offlineVaultMode&&offlineSnapshot){screen=control.dataset.offlineScreen;extendOfflineLock();renderTrustedOffline();return}
  const action=event.target.closest('[data-action]')?.dataset.action;
  if(action==='lock-offline'&&offlineVaultMode){lockOfflineSnapshot();return}
  if(action==='forget-offline'&&!offlineVaultMode){
    if(!window.confirm('Forget the encrypted offline household snapshot from this browser?'))return;
    try{await clearTrustedSnapshot();trustedOfflineInfo=null;message='Encrypted offline data was forgotten from this browser.';error='';render()}
    catch{error='Offline data could not be removed from this browser.';render()}
  }
});
async function authSubmit(event){event.preventDefault();const f=new FormData(event.currentTarget),setup=!!f.get('household');try{const res=await fetch(setup?'/api/setup':'/api/login',{method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',body:JSON.stringify(Object.fromEntries(f))});const data=await res.json();if(!res.ok)throw Error(data.error);await clearSnapshotForDifferentIdentity(data.user).catch(()=>{});localStorage.removeItem(SIGNED_OUT);me=data.user;csrf=data.csrf;authState='authenticated';await recoverInterruptedQueue(me.householdId,me.id).catch(()=>{});if(me.role==='display')screen='wall';await loadData();startLive();}catch(e){error=e.message||'Could not reach your household server.';renderAuth(setup)}}
async function invitationClaimSubmit(event){
  event.preventDefault();
  try {
    const response=await fetch('/api/invitations/redeem',{method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',body:JSON.stringify(Object.fromEntries(new FormData(event.currentTarget)))});
    const data=await response.json();
    if(!response.ok)throw Error(data.error||'Invitation could not be accepted.');
    await clearSnapshotForDifferentIdentity(data.user).catch(()=>{});localStorage.removeItem(SIGNED_OUT);me=data.user;csrf=data.csrf;authState='authenticated';screen=me.role==='display'?'wall':'today';error='';
    await recoverInterruptedQueue(me.householdId,me.id).catch(()=>{});await loadData();startLive();
  }catch(err){error=err.message||'Invitation could not be accepted.';renderAuth(false)}
}

async function searchChoreHistory(filters, cursor = null, append = false) {
  if (!me || screen !== 'tasks' || choreHistorySearch?.loading) return;
  const memberId = me.id;
  const query = new URLSearchParams({
    status: filters.status || 'all',
    member: filters.member || '',
    limit: '50',
  });
  if (filters.dateFrom) query.set('date_from', filters.dateFrom);
  if (filters.dateTo) query.set('date_to', filters.dateTo);
  if (cursor) query.set('cursor', cursor);
  const previous = choreHistorySearch;
  choreHistorySearch = { filters, entries: append ? previous?.entries || [] : [], nextCursor: append ? previous?.nextCursor || null : null, loading: true };
  error = '';
  render();
  try {
    const response = await api(`/api/chores/history?${query}`);
    if (response.status === 401) return expireLocalSession();
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Chore history could not be loaded.');
    if (!me || me.id !== memberId || screen !== 'tasks') return;
    const entries = append && previous ? [...previous.entries, ...data.entries] : data.entries;
    choreHistorySearch = { filters, entries, nextCursor: data.nextCursor, loading: false };
    render();
  } catch (err) {
    if (!me || me.id !== memberId || screen !== 'tasks') return;
    choreHistorySearch = { filters, entries: append ? previous?.entries || [] : [], nextCursor: append ? previous?.nextCursor || null : null, loading: false };
    error = err.message || 'Chore history could not be loaded.';
    render();
  }
}

async function searchPropertyCareHistory(kind, filters, cursor = null, append = false) {
  const isMaintenance = kind === 'maintenance';
  const targetScreen = isMaintenance ? 'maintenance' : 'vehicles';
  const previous = isMaintenance ? maintenanceHistorySearch : vehicleHistorySearch;
  if (!me || screen !== targetScreen || previous?.loading) return;
  const memberId = me.id;
  const query = new URLSearchParams({ limit: '50' });
  for (const field of ['dateFrom', 'dateTo']) if (filters[field]) query.set(field === 'dateFrom' ? 'date_from' : 'date_to', filters[field]);
  if (isMaintenance) {
    if (filters.category) query.set('category', filters.category);
    if (filters.asset) query.set('asset', filters.asset);
  } else {
    if (filters.vehicle) query.set('vehicle', filters.vehicle);
    if (filters.serviceType) query.set('service_type', filters.serviceType);
  }
  if (cursor) query.set('cursor', cursor);
  const state = { filters, entries: append ? previous?.entries || [] : [],
    nextCursor: append ? previous?.nextCursor || null : null, loading: true };
  if (isMaintenance) maintenanceHistorySearch = state;
  else vehicleHistorySearch = state;
  error = '';
  render();
  try {
    const path = isMaintenance ? '/api/maintenance/history' : '/api/vehicles/history';
    const response = await api(`${path}?${query}`);
    if (response.status === 401) return expireLocalSession();
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'History could not be loaded.');
    if (!me || me.id !== memberId || screen !== targetScreen) return;
    const entries = append && previous ? [...previous.entries, ...data.entries] : data.entries;
    const result = { filters, entries, nextCursor: data.nextCursor, loading: false };
    if (isMaintenance) maintenanceHistorySearch = result;
    else vehicleHistorySearch = result;
    render();
  } catch (err) {
    if (!me || me.id !== memberId || screen !== targetScreen) return;
    const result = { filters, entries: append ? previous?.entries || [] : [],
      nextCursor: append ? previous?.nextCursor || null : null, loading: false };
    if (isMaintenance) maintenanceHistorySearch = result;
    else vehicleHistorySearch = result;
    error = err.message || 'History could not be loaded.';
    render();
  }
}

async function searchInventoryHistory(filters, cursor = null, append = false) {
  if (!me || screen !== 'inventory' || inventoryHistorySearch?.loading) return;
  const memberId = me.id;
  const previous = inventoryHistorySearch;
  const query = new URLSearchParams({ limit: '50', direction: filters.direction || 'all' });
  for (const field of ['dateFrom', 'dateTo']) if (filters[field]) query.set(field === 'dateFrom' ? 'date_from' : 'date_to', filters[field]);
  for (const field of ['item', 'location']) if (filters[field]) query.set(field, filters[field]);
  if (cursor) query.set('cursor', cursor);
  inventoryHistorySearch = { filters, entries: append ? previous?.entries || [] : [],
    nextCursor: append ? previous?.nextCursor || null : null, loading: true };
  error = '';
  render();
  try {
    const response = await api(`/api/inventory/history?${query}`);
    if (response.status === 401) return expireLocalSession();
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Stock history could not be loaded.');
    if (!me || me.id !== memberId || screen !== 'inventory') return;
    inventoryHistorySearch = { filters,
      entries: append && previous ? [...previous.entries, ...data.entries] : data.entries,
      nextCursor: data.nextCursor, loading: false };
    render();
  } catch (err) {
    if (!me || me.id !== memberId || screen !== 'inventory') return;
    inventoryHistorySearch = { filters, entries: append ? previous?.entries || [] : [],
      nextCursor: append ? previous?.nextCursor || null : null, loading: false };
    error = err.message || 'Stock history could not be loaded.';
    render();
  }
}

app.addEventListener('submit', event => {
  const form = event.target;
  if (form.id === 'inventory-history-search-form') {
    event.preventDefault();
    const fields = new FormData(form);
    void searchInventoryHistory({
      dateFrom: String(fields.get('dateFrom') || ''), dateTo: String(fields.get('dateTo') || ''),
      item: String(fields.get('item') || ''), location: String(fields.get('location') || ''),
      direction: String(fields.get('direction') || 'all'),
    });
    return;
  }
  if (form.id === 'maintenance-history-search-form') {
    event.preventDefault();
    const fields = new FormData(form);
    void searchPropertyCareHistory('maintenance', {
      dateFrom: String(fields.get('dateFrom') || ''), dateTo: String(fields.get('dateTo') || ''),
      category: String(fields.get('category') || ''), asset: String(fields.get('asset') || ''),
    });
    return;
  }
  if (form.id === 'vehicle-history-search-form') {
    event.preventDefault();
    const fields = new FormData(form);
    void searchPropertyCareHistory('vehicles', {
      dateFrom: String(fields.get('dateFrom') || ''), dateTo: String(fields.get('dateTo') || ''),
      vehicle: String(fields.get('vehicle') || ''), serviceType: String(fields.get('serviceType') || ''),
    });
    return;
  }
  if (form.id !== 'chore-history-search-form') return;
  event.preventDefault();
  const fields = new FormData(form);
  void searchChoreHistory({
    dateFrom: String(fields.get('dateFrom') || ''),
    dateTo: String(fields.get('dateTo') || ''),
    status: String(fields.get('status') || 'all'),
    member: ['owner', 'admin', 'adult'].includes(me?.role) ? String(fields.get('member') || '') : '',
  });
});

async function loadData({ background = false } = {}) {
  if (!me) return;
  const memberId = me.id;
  const view = screen;
  const sequence = ++loadSequence;
  const current = () => sequence === loadSequence && me?.id === memberId && screen === view;
  const kinds = [{ calendar: 'event', tasks: 'task', meals: 'meal', recipes: 'recipe',
        inventory: 'inventory', rewards: 'reward', announcements: 'announcement' }[view] || 'task'];
  if (!calendarState.anchor) calendarState.anchor = householdDate(me.timezone);
  if (view === 'budget' && !budgetMonth) budgetMonth = householdDate(me.timezone).slice(0, 7);
  const range = rangeFor(calendarState);
  const calendarQuery = new URLSearchParams({ from: range.start, to: range.end, member: calendarState.member, calendar: calendarState.calendarId });
  if (!choreDay) choreDay = householdDate(me.timezone);
  if (!mealDate) mealDate = householdDate(me.timezone);
  const paths = ['/api/members', '/api/summary', ...(view === 'wall'
    ? ['/api/dashboard','/api/announcements','/api/photos/display'] : view === 'announcements'
    ? [`/api/announcements?include_expired=${showExpired}`] : view === 'today' ? ['/api/dashboard'] : view === 'calendar'
    ? [`/api/calendar?${calendarQuery}`] : view === 'shopping'
    ? [`/api/shopping?list=${encodeURIComponent(shoppingList)}`] : view === 'tasks'
    ? [`/api/chores?date=${encodeURIComponent(choreDay)}`, '/api/items?kind=task'] : view === 'rewards'
    ? ['/api/rewards'] : view === 'meals' ? [`/api/meals?date=${encodeURIComponent(mealDate)}`]
    : view === 'recipes' ? ['/api/recipes'] : view === 'six' ? ['/api/six']
    : view === 'habits' ? ['/api/habits'] : view === 'allowance' ? ['/api/allowance']
    : view === 'budget' ? [`/api/budget?month=${encodeURIComponent(budgetMonth)}`,
        ...(budgetReportRange ? [`/api/budget/report?${new URLSearchParams(budgetReportRange)}`] : []),
        ...(budgetArchiveSearch?.hasSearched ? [{ path: '/api/budget/archive-search', options: { method: 'POST',
          body: JSON.stringify({ ...budgetArchiveSearch.filters, limit: 50 }) } }] : [])]
    : view === 'documents' ? [{ path: '/api/documents/search', options: { method: 'POST', body: JSON.stringify({ q: documentQuery, category: documentCategory }) } },
        ...(['owner','admin','adult'].includes(me.role) ? ['/api/documents/targets'] : [])]
    : view === 'photos' ? [{ path: '/api/photos/search', options: { method: 'POST', body: JSON.stringify({ q: photoQuery, album: photoAlbum, favoritesOnly: photoFavoritesOnly }) } }]
    : view === 'devotional' ? ['/api/devotional']
    : view === 'emergency' ? ['/api/emergency']
    : view === 'notifications' ? ['/api/notifications']
    : view === 'inventory' ? [`/api/inventory?location=${encodeURIComponent(inventoryLocation)}`]
    : view === 'maintenance' || view === 'vehicles' ? ['/api/maintenance']
    : view === 'members' ? [
        ...(['owner','admin'].includes(me.role) ? ['/api/invitations'] : []),
        ...(['owner','admin','adult'].includes(me.role) ? ['/api/parent-pin/status'] : []),
      ]
    : view === 'settings' ? [...(['owner','admin','adult','child'].includes(me.role) ? ['/api/sessions'] : []),
      '/api/dashboard/preferences', '/api/dashboard/display-preferences'] : kinds.map(kind => `/api/items?kind=${kind}`))];
  try {
    const responses = await Promise.all(paths.map(path => typeof path === 'string' ? api(path) : api(path.path, path.options)));
    if (!current()) return;
    if (responses.some(response => response.status === 401)) {
      await expireLocalSession();
      return;
    }
    if (responses.some(response => !response.ok)) throw Error('Household data could not be refreshed.');
    const [directory, summary, ...records] = await Promise.all(responses.map(response => response.json()));
    if (!current()) return;
    if (background && performance.now() - latestInteraction < 350) {
      scheduleLiveRefresh();
      return;
    }
    members = directory.members.map(member => ({
      ...member, points: summary.members.find(entry => entry.id === member.id)?.points || 0,
    }));
    if (view === 'wall') {
      [dashboardData, announcementData, wallPhotoData] = records;
      items = [];
    } else if (view === 'announcements') {
      [announcementData] = records;
      items = [];
    } else if (view === 'today') {
      dashboardData = records[0];
      items = [...dashboardData.chores, ...dashboardData.overdue, ...dashboardData.unscheduled];
    } else if (view === 'calendar') {
      calendarData = records[0];
      calendarSubscriptionData = null;
      calendarSubscriptionsEnabled = false;
      if (['owner', 'admin', 'adult'].includes(me.role)) {
        const subscriptionResponse = await api('/api/calendar/subscriptions');
        if (!current()) return;
        if (subscriptionResponse.status === 401) return expireLocalSession();
        if (subscriptionResponse.status !== 404) {
          if (!subscriptionResponse.ok) throw Error('Calendar subscription status could not be refreshed.');
          calendarSubscriptionData = await subscriptionResponse.json();
          calendarSubscriptionsEnabled = true;
        }
      }
      items = [];
    } else if (view === 'habits') {
      [habitsData] = records;
      items = [];
    } else if (view === 'allowance') {
      [allowanceData] = records;
      items = [];
    } else if (view === 'budget') {
      [budgetData] = records;
      let budgetRecord = 1;
      if (budgetReportRange) budgetData.rangeReport = records[budgetRecord++];
      if (budgetArchiveSearch?.hasSearched) {
        budgetArchiveSearch = { ...budgetArchiveSearch, result: records[budgetRecord], loading: false,
          loadingMore: false, error: '' };
        budgetData.archiveSearch = budgetArchiveSearch;
      }
      items = [];
    } else if (view === 'devotional') {
      [devotionalData] = records;
      items = [];
    } else if (view === 'emergency') {
      [emergencyData] = records;
      items = [];
    } else if (view === 'notifications') {
      [notificationsData] = records;
      items = [];
    } else if (view === 'documents') {
      [documentData] = records;
      documentTargets = records[1]?.targets || [];
      items = [];
    } else if (view === 'photos') {
      [photoData] = records;
      items = [];
    } else if (view === 'settings') {
      sessionsData = records.find(record => Array.isArray(record.sessions))?.sessions || [];
      dashboardPreferences = records.find(record => Array.isArray(record.visibleSections))
        || { visibleSections: [...TODAY_SECTIONS], version: 0 };
      wallDisplayPreferences = records.find(record => Array.isArray(record.enabledWidgets)) || null;
      trustedOfflineInfo = await trustedSnapshotInfo().catch(() => null);
      items = [];
      settingsLoading = false;
      settingsLoadFailed = false;
    } else if (view === 'members') {
      let record = 0;
      invitationData = ['owner','admin'].includes(me.role) ? records[record++]?.invitations || [] : [];
      parentPinConfigured = ['owner','admin','adult'].includes(me.role) ? !!records[record]?.configured : false;
      items = [];
    } else if (view === 'inventory') {
      [inventoryData] = records;
      items = [];
    } else if (view === 'maintenance' || view === 'vehicles') {
      [propertyCareData] = records;
      items = [];
    } else if (view === 'six') {
      [sixData] = records;
      items = [];
      clearTimeout(sixPoll);
      if (sixData.jobs.some(job => ['queued', 'running'].includes(job.state))) {
        sixPoll = setTimeout(() => { if (screen === 'six') void loadData(); }, 2500);
      }
    } else if (view === 'meals') {
      [mealData] = records;
      recipeData = mealData.recipes;
      items = [];
    } else if (view === 'recipes') {
      recipeData = records[0].recipes;
      items = [];
    } else if (view === 'tasks') {
      [choreData] = records;
      items = records[1].items;
    } else if (view === 'rewards') {
      [rewardData] = records;
      items = [];
    } else if (view === 'shopping') {
      shoppingData = records[0];
      items = shoppingData.items;
    } else {
      items = records.flatMap(record => record.items);
    }
    offline = false;
    authState = 'authenticated';
    void refreshQueuedOperations();
    if (!formHasDraft()) render();
    void flushQueue();
  } catch (err) {
    if (!current()) return;
    offline = err instanceof TypeError || !navigator.onLine;
    if (offline) authState = 'offline-authorized';
    else error = err.message;
    if (view === 'budget' && budgetArchiveSearch?.hasSearched) {
      budgetArchiveSearch = { ...budgetArchiveSearch, loading: false, loadingMore: false,
        error: 'Archived records could not be searched. Try again.' };
    }
    if (view === 'settings') {
      settingsLoading = false;
      settingsLoadFailed = true;
    }
    if (!formHasDraft()) render();
  }
}

function openCalendarForm(event = null, occurrence = null) {
  const recurringOccurrence = Boolean(event?.rule && occurrence);
  calendarDraft = event ? {
    ...event,
    seriesStart: event.seriesStart || event.start,
    seriesEnd: event.seriesEnd || event.end,
    scope: recurringOccurrence ? 'occurrence' : event.scope,
    draftStart: recurringOccurrence ? event.occurrenceLocalStart || event.start : event.start,
    draftEnd: recurringOccurrence ? event.occurrenceLocalEnd || event.end : event.end,
  } : null;
  calendarOccurrence = occurrence;
  calendarAllDay = event?.allDay || false;
  if (!calendarState.anchor) calendarState.anchor = householdDate(me.timezone);
  screen = 'calendar-form';
  error = '';
  message = '';
  render();
}

function calendarFields(form) {
  const fields = Object.fromEntries(new FormData(form));
  const scope = fields.scope || calendarDraft?.scope || 'series';
  const occurrenceOnly = scope === 'occurrence' && !!calendarOccurrence;
  const rule = fields.repeat === 'imported' ? calendarDraft?.rule : undefined;
  return {
    ...fields, scope, allDay: calendarAllDay, rule: occurrenceOnly ? null : rule, timezone: calendarDraft?.timezone,
    repeat: occurrenceOnly || rule ? '' : fields.repeat,
    exceptions: occurrenceOnly ? [] : (fields.exceptions || '').split(/[,\s]+/).filter(Boolean),
    occurrenceDate: occurrenceOnly ? calendarOccurrence : undefined,
    expectedVersion: calendarDraft?.version,
  };
}

function dateInCalendarInput(value, target, allDay) {
  if (!target) return value;
  if (allDay) return target.slice(0, 10);
  const time = value.includes('T') ? value.slice(11, 16) : target.slice(11, 16);
  return `${target.slice(0, 10)}T${time}`;
}

async function saveCalendar(path, method, fields) {
  const memberId = me?.id;
  const view = screen;
  try {
    const response = await api(path, {
      method, body: JSON.stringify({ ...fields, csrf, mutationId: crypto.randomUUID() }),
    });
    if (me?.id !== memberId || screen !== view) return;
    if (response.status === 401) return expireLocalSession();
    const data = response.status === 204 ? null : await response.json();
    if (!response.ok) throw Error(data.error || 'The event could not be saved.');
    if (path === '/api/calendars' && data?.id) calendarState.calendarId = data.id;
    if (data?.start && (method === 'POST' || ['occurrence', 'future'].includes(fields.scope))) {
      calendarState.anchor = data.start.slice(0, 10);
    }
    if (path.endsWith('/import')) document.querySelector('#calendar-import').reset();
    message = path.endsWith('/import') ? `Imported ${data.created} events.`
      : path === '/api/calendars' ? 'Calendar created.' : 'Calendar updated.';
    error = '';
    calendarDraft = null;
    screen = 'calendar';
    await loadData();
  } catch (err) {
    if (me?.id !== memberId || screen !== view) return;
    showFormError(err instanceof TypeError ? 'Reconnect to change the calendar.' : err.message);
  }
}

async function changeCalendarSubscription(action, subscriptionId = '', fields = {}) {
  if (calendarSubscriptionSaving || calendarSubscriptionBusy) return;
  const memberId = me?.id;
  const view = screen;
  if (action === 'create') calendarSubscriptionSaving = true;
  else calendarSubscriptionBusy = subscriptionId;
  let path = '/api/calendar/subscriptions';
  let method = 'POST';
  let body = { ...fields, csrf };
  if (action === 'sync') {
    path += `/${encodeURIComponent(subscriptionId)}/sync`;
    body = { csrf };
  } else if (action === 'delete') {
    path += `/${encodeURIComponent(subscriptionId)}`;
    method = 'DELETE';
    body = { csrf, mutationId: crypto.randomUUID() };
  } else {
    body.mutationId = crypto.randomUUID();
  }
  try {
    const response = await api(path, { method, body: JSON.stringify(body) });
    if (me?.id !== memberId || screen !== view) return;
    if (response.status === 401) return expireLocalSession();
    const data = response.status === 204 ? null : await response.json();
    if (!response.ok) throw Error(data?.error || 'Calendar subscription could not be changed.');
    message = action === 'create' ? (fields.syncMode === 'bidirectional'
      ? 'Bidirectional CalDAV source added. Household changes will sync after confirmation.'
      : 'Read-only calendar source added.')
      : action === 'delete' ? 'Calendar source removed.'
        : data?.status === 'error' ? 'Calendar source sync needs attention.' : 'Calendar source synchronized.';
    error = '';
    await loadData();
  } catch (err) {
    if (me?.id !== memberId || screen !== view) return;
    showFormError(err instanceof TypeError ? 'Reconnect to manage calendar subscriptions.' : err.message);
  } finally {
    calendarSubscriptionSaving = false;
    calendarSubscriptionBusy = '';
    if (screen === 'calendar') render();
  }
}

async function toggleCalendarConflicts(subscriptionId) {
  if (calendarConflictBusy) return;
  if (calendarConflictData?.subscriptionId === subscriptionId) {
    calendarConflictData = null;
    render();
    return;
  }
  const memberId = me?.id;
  calendarConflictBusy = subscriptionId;
  render();
  try {
    const response = await api(`/api/calendar/subscriptions/${encodeURIComponent(subscriptionId)}/conflicts`, {
      cache: 'no-store',
    });
    if (me?.id !== memberId || screen !== 'calendar') return;
    if (response.status === 401) return expireLocalSession();
    const data = await response.json();
    if (!response.ok) throw Error(data?.error || 'Calendar conflicts could not be loaded.');
    calendarConflictData = { subscriptionId, conflicts: Array.isArray(data.conflicts) ? data.conflicts : [] };
  } catch (err) {
    if (me?.id === memberId && screen === 'calendar') showFormError(
      err instanceof TypeError ? 'Reconnect to review calendar conflicts.' : err.message);
  } finally {
    calendarConflictBusy = '';
    if (screen === 'calendar') render();
  }
}

async function resolveCalendarConflict(subscriptionId, conflict, choice) {
  if (!conflict || calendarConflictBusy) return;
  const remoteMissing = conflict.safeErrorCode === 'remote_missing';
  const message = choice === 'use_remote'
    ? (remoteMissing
      ? `Use the remote version for “${conflict.localTitle}”? This will remove the local event.`
      : `Replace “${conflict.localTitle}” with the remote version “${conflict.remoteTitle || ''}”?`)
    : `Keep the local version of “${conflict.localTitle}” and retry its conditional sync?`;
  if (!window.confirm(message)) return;
  const memberId = me?.id;
  const view = screen;
  calendarConflictBusy = conflict.id;
  render();
  try {
    const response = await api(`/api/calendar/subscriptions/${encodeURIComponent(subscriptionId)}` +
      `/conflicts/${encodeURIComponent(conflict.id)}/resolve`, {
        method: 'POST', body: JSON.stringify({ csrf, mutationId: crypto.randomUUID(), choice,
          expectedVersion: conflict.eventVersion }),
      });
    if (me?.id !== memberId || screen !== view) return;
    if (response.status === 401) return expireLocalSession();
    const data = await response.json();
    if (!response.ok) throw Error(data?.error || 'Calendar conflict could not be resolved.');
    message = choice === 'use_remote' ? 'Remote calendar version applied.' : 'Local calendar version queued for sync.';
    calendarConflictData = null;
    error = '';
    await loadData();
  } catch (err) {
    if (me?.id === memberId && screen === view) showFormError(
      err instanceof TypeError ? 'Reconnect to resolve calendar conflicts.' : err.message);
  } finally {
    calendarConflictBusy = '';
    if (screen === 'calendar') render();
  }
}

async function changeCalendarProvider(action, providerOrAccount) {
  if (calendarProviderBusy) return;
  const memberId = me?.id;
  const provider = action === 'disconnect'
    ? (calendarSubscriptionData?.providers || []).find(item => item.id === providerOrAccount)?.provider
    : providerOrAccount;
  if (!provider && action !== 'disconnect') return;
  calendarProviderBusy = providerOrAccount;
  const button = action === 'disconnect'
    ? document.querySelector(`[data-calendar-provider-disconnect="${CSS.escape(providerOrAccount)}"]`)
    : document.querySelector(`[data-calendar-provider-${action}="${CSS.escape(providerOrAccount)}"]`);
  if (button) button.disabled = true;
  try {
    if (action === 'connect') {
      const response = await api(`/api/calendar/providers/${encodeURIComponent(provider)}/connect`, {
        method: 'POST', cache: 'no-store', body: JSON.stringify({ csrf }),
      });
      if (me?.id !== memberId || screen !== 'calendar') return;
      if (response.status === 401) return expireLocalSession();
      const data = await response.json();
      if (!response.ok) throw Error(data?.error || 'Calendar provider could not be connected.');
      const destination = new URL(data.authorizationUrl);
      const trustedHost = provider === 'google' ? 'accounts.google.com' : 'login.microsoftonline.com';
      if (destination.protocol !== 'https:' || destination.hostname !== trustedHost
          || destination.username || destination.password || destination.port) {
        throw Error('Calendar provider authorization address was rejected.');
      }
      window.location.assign(destination.href);
      return;
    }
    if (action === 'calendars') {
      const response = await api(`/api/calendar/providers/${encodeURIComponent(provider)}/calendars`, {
        method: 'GET', cache: 'no-store',
      });
      if (me?.id !== memberId || screen !== 'calendar') return;
      if (response.status === 401) return expireLocalSession();
      const data = await response.json();
      if (!response.ok) throw Error(data?.error || 'Provider calendars could not be loaded.');
      const calendars = Array.isArray(data.calendars) ? data.calendars.filter(calendar =>
        typeof calendar?.id === 'string' && calendar.id && typeof calendar?.name === 'string') : [];
      calendarProviderCalendars[provider] = calendars.slice(0, 100);
      const form = document.querySelector('#calendar-subscription-form');
      if (!form) return;
      updateProviderCalendarChoices(form, provider);
      return;
    }
    if (action === 'disconnect') {
      if (!window.confirm('Disconnect this provider? Remove its read-only calendar sources first.')) return;
      const response = await api(`/api/calendar/providers/accounts/${encodeURIComponent(providerOrAccount)}`, {
        method: 'DELETE', cache: 'no-store', body: JSON.stringify({ csrf }),
      });
      if (me?.id !== memberId || screen !== 'calendar') return;
      if (response.status === 401) return expireLocalSession();
      if (!response.ok) {
        const data = await response.json();
        throw Error(data?.error || 'Calendar provider could not be disconnected.');
      }
      message = 'Calendar provider disconnected.';
      error = '';
      await loadData();
    }
  } catch (err) {
    if (me?.id !== memberId || screen !== 'calendar') return;
    showFormError(err instanceof TypeError ? 'Reconnect to manage calendar providers.' : err.message);
  } finally {
    calendarProviderBusy = '';
    if (button) button.disabled = false;
    if (action !== 'calendars' && screen === 'calendar') render();
  }
}

function updateProviderCalendarChoices(form, provider) {
  const fieldset = form?.querySelector('[data-provider-calendar-list]');
  const selector = form?.querySelector('[data-provider-calendar-select]');
  const status = form?.querySelector('[data-provider-calendar-status]');
  if (!fieldset || !selector) return;
  const isProvider = provider === 'google' || provider === 'microsoft';
  fieldset.hidden = !isProvider;
  selector.required = isProvider;
  selector.replaceChildren();
  const calendars = isProvider ? calendarProviderCalendars[provider] || [] : [];
  const placeholder = document.createElement('option');
  placeholder.value = '';
  placeholder.textContent = calendars.length ? 'Choose a calendar' : 'Load calendars above first';
  selector.append(placeholder);
  for (const calendar of calendars) {
    const option = document.createElement('option');
    option.value = calendar.id;
    option.textContent = calendar.name;
    selector.append(option);
  }
  if (status) status.textContent = calendars.length
    ? `${calendars.length} provider calendars loaded.`
    : isProvider ? 'Load calendars from the connected account before adding a source.' : '';
}

async function discoverCalDAV(form) {
  if (calendarDiscoveryBusy || !form || form.elements.sourceType?.value !== 'caldav') return;
  const url = String(form.elements.url?.value || '').trim();
  const username = String(form.elements.username?.value || '').trim();
  const appPassword = String(form.elements.appPassword?.value || '');
  if (!url || !username || !appPassword) {
    const status = form.querySelector('[data-caldav-discovery-status]');
    if (status) status.textContent = 'Enter the CalDAV server URL and account credentials first.';
    return;
  }
  const button = form.querySelector('[data-caldav-discover]');
  const panel = form.querySelector('[data-caldav-discovery]');
  const selector = form.querySelector('[data-caldav-select]');
  const status = form.querySelector('[data-caldav-discovery-status]');
  if (!button || !panel || !selector || !status) return;
  const memberId = me?.id;
  calendarDiscoveryBusy = true;
  button.disabled = true;
  panel.hidden = false;
  selector.replaceChildren();
  status.textContent = 'Finding calendars…';
  try {
    const response = await api('/api/calendar/subscriptions/discover', {
      method: 'POST', cache: 'no-store', body: JSON.stringify({
        csrf, mutationId: crypto.randomUUID(), url, username, appPassword,
      }),
    });
    if (me?.id !== memberId || screen !== 'calendar') return;
    if (response.status === 401) return expireLocalSession();
    const data = await response.json();
    if (!response.ok) throw Error(data?.error || 'Calendar discovery failed.');
    const calendars = Array.isArray(data.calendars) ? data.calendars : [];
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = 'Choose a calendar';
    selector.append(placeholder);
    for (const calendar of calendars) {
      if (typeof calendar?.url !== 'string' || typeof calendar?.name !== 'string') continue;
      const option = document.createElement('option');
      option.value = calendar.url;
      option.textContent = calendar.name;
      selector.append(option);
    }
    status.textContent = selector.options.length > 1
      ? `Found ${selector.options.length - 1} event calendars. Choose one to fill the source URL.`
      : 'No event calendars were found on this account.';
  } catch (err) {
    if (me?.id !== memberId || screen !== 'calendar') return;
    status.textContent = err instanceof TypeError
      ? 'Reconnect to discover calendars.' : err.message;
  } finally {
    calendarDiscoveryBusy = false;
    if (button.isConnected) button.disabled = false;
  }
}

function showFormError(text) {
  error = text;
  const main = document.querySelector('.main');
  if (!main) return;
  let notice = main.querySelector('.notice.error');
  if (!notice) {
    notice = document.createElement('div');
    notice.className = 'notice error';
    notice.setAttribute('role', 'alert');
    main.prepend(notice);
  }
  notice.textContent = text;
}

app.addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button || !me) return;
  const action = button.dataset;
  if (action.dashboardList) {
    shoppingList = action.dashboardList;
    screen = 'shopping';
    void loadData();
    return;
  }
  if ('calendarNew' in action) return openCalendarForm();
  if ('caldavDiscover' in action) {
    void discoverCalDAV(button.closest('#calendar-subscription-form'));
    return;
  }
  if (action.calendarProviderConnect) {
    void changeCalendarProvider('connect', action.calendarProviderConnect);
    return;
  }
  if (action.calendarProviderCalendars) {
    void changeCalendarProvider('calendars', action.calendarProviderCalendars);
    return;
  }
  if (action.calendarProviderDisconnect) {
    void changeCalendarProvider('disconnect', action.calendarProviderDisconnect);
    return;
  }
  if ('calendarEdit' in action) {
    const selected = [...(calendarData?.events || []), ...(calendarData?.unscheduled || [])]
      .find(entry => entry.id === action.calendarEdit
        && (!action.calendarOccurrence || entry.occurrenceDate === action.calendarOccurrence));
    if (selected) openCalendarForm(selected, action.calendarOccurrence);
    return;
  }
  if ('calendarDelete' in action) {
    if (calendarDraft?.id && window.confirm('Delete this event and its recurring dates?')) {
      void saveCalendar(`/api/calendar/${encodeURIComponent(calendarDraft.id)}`, 'DELETE', { expectedVersion: calendarDraft.version });
    }
    return;
  }
  if ('calendarSkip' in action) {
    const { id, title, details, start, end, allDay, assignedTo, rule, version, exceptions, timezone, category, calendarId } = calendarDraft;
    void saveCalendar(`/api/calendar/${encodeURIComponent(id)}`, 'PUT', {
      title, details, start, end, allDay, assignedTo: assignedTo || '', rule, timezone, category, calendarId, expectedVersion: version,
      exceptions: [...new Set([...exceptions, action.calendarSkip])],
    });
    return;
  }
  if (action.calendarSubscriptionSync) {
    void changeCalendarSubscription('sync', action.calendarSubscriptionSync);
    return;
  }
  if (action.calendarConflictList) {
    void toggleCalendarConflicts(action.calendarConflictList);
    return;
  }
  if (action.calendarConflictKeep || action.calendarConflictRemote) {
    const conflict = (calendarConflictData?.conflicts || []).find(item =>
      item.id === (action.calendarConflictKeep || action.calendarConflictRemote));
    if (conflict && calendarConflictData?.subscriptionId) {
      void resolveCalendarConflict(calendarConflictData.subscriptionId, conflict,
        action.calendarConflictKeep ? 'keep_local' : 'use_remote');
    }
    return;
  }
  if (action.calendarSubscriptionDelete) {
    if (window.confirm('Remove this feed and its imported events?')) {
      void changeCalendarSubscription('delete', action.calendarSubscriptionDelete);
    }
    return;
  }
  if ('calendarCancel' in action) {
    screen = 'calendar';
    calendarDraft = null;
  } else if (action.calendarView) calendarState.view = action.calendarView;
  else if (action.calendarDay) {
    calendarState.anchor = action.calendarDay;
    calendarState.view = 'day';
  } else if (action.calendarStep) calendarState.anchor = moveCalendar(calendarState, Number(action.calendarStep));
  else if ('calendarToday' in action) calendarState.anchor = householdDate(me.timezone);
  else return;
  error = '';
  void loadData();
});

app.addEventListener('change', event => {
  if (event.target.id === 'calendar-member') {
    calendarState.member = event.target.value;
    void loadData();
  } else if (event.target.id === 'calendar-category') {
    calendarState.category = event.target.value;
    render();
  } else if (event.target.id === 'calendar-collection') {
    calendarState.calendarId = event.target.value;
    void loadData();
  } else if (event.target.name === 'scope' && event.target.form?.id === 'calendar-event-form') {
    const form = event.target.form;
    const previousScope = calendarDraft?.scope || 'occurrence';
    const scope = event.target.value;
    let start = form.elements.start.value;
    let end = form.elements.end.value;
    if (previousScope !== scope && (previousScope === 'series' || scope === 'series')) {
      const startTarget = scope === 'series' ? calendarDraft?.seriesStart
        : calendarDraft?.occurrenceLocalStart || calendarDraft?.seriesStart;
      const endTarget = scope === 'series' ? calendarDraft?.seriesEnd
        : calendarDraft?.occurrenceLocalEnd || calendarDraft?.seriesEnd;
      start = dateInCalendarInput(start, startTarget, calendarAllDay);
      end = dateInCalendarInput(end, endTarget, calendarAllDay);
      form.elements.start.value = start;
      form.elements.end.value = end;
    }
    const occurrenceOnly = event.target.value === 'occurrence';
    form.elements.repeat.disabled = occurrenceOnly;
    form.elements.exceptions.disabled = occurrenceOnly;
    calendarDraft = { ...calendarDraft, scope, draftStart: start, draftEnd: end };
  } else if (event.target.name === 'allDay' && event.target.form?.id === 'calendar-event-form') {
    const fields = calendarFields(event.target.form);
    const originalRule = calendarDraft?.rule;
    calendarAllDay = event.target.checked;
    if (calendarAllDay && fields.start && fields.start.slice(0, 10) === fields.end.slice(0, 10)) {
      fields.end = shiftDay(fields.start.slice(0, 10), 1);
    }
    calendarDraft = { ...calendarDraft, ...fields, draftStart: fields.start, draftEnd: fields.end,
      rule: fields.scope === 'occurrence' ? originalRule : fields.rule || (fields.repeat ? `FREQ=${fields.repeat.toUpperCase()}` : null) };
    render();
  }
});

app.addEventListener('submit', async event => {
  const form = event.target;
  if (form.matches('[data-chore-routine-times]')) {
    event.preventDefault();
    const reminderTimes = Object.fromEntries(new FormData(form));
    void saveDomain('/api/chores/routines/order', 'PUT', {
      order: choreData?.routineOrder || ['morning', 'anytime', 'bedtime'],
      reminderTimes, expectedVersion: choreData?.routineOrderVersion,
    }, 'Routine reminder times saved.', 'tasks');
    return;
  }
  if (form.id === 'calendar-event-form') {
    event.preventDefault();
    const path = calendarDraft?.id ? `/api/calendar/${encodeURIComponent(calendarDraft.id)}` : '/api/calendar';
    void saveCalendar(path, calendarDraft?.id ? 'PUT' : 'POST', calendarFields(form));
    return;
  }
  if (form.id === 'calendar-collection-form') {
    event.preventDefault();
    void saveCalendar('/api/calendars', 'POST', Object.fromEntries(new FormData(form)));
    return;
  }
  if (form.id === 'calendar-subscription-form') {
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(form));
    const source = String(fields.sourceType || 'ics');
    const payload = { sourceType: source, name: String(fields.name || ''),
      calendarId: String(fields.calendarId || '') };
    if (source === 'google' || source === 'microsoft') {
      const account = (calendarSubscriptionData?.providers || []).find(item => item.provider === source);
      if (!account) {
        showFormError('Connect this provider before adding one of its calendars.');
        return;
      }
      payload.providerAccountId = account.id;
      payload.externalCalendarId = String(fields.externalCalendarId || '');
    } else {
      payload.url = String(fields.url || '');
    }
    if (source === 'caldav') {
      payload.username = String(fields.username || '');
      payload.appPassword = String(fields.appPassword || '');
      payload.syncMode = String(fields.syncMode || 'read_only');
    }
    void changeCalendarSubscription('create', '', payload);
    return;
  }
  if (form.id === 'calendar-import') {
    event.preventDefault();
    const file = form.elements.ics.files[0];
    if (file.size > 128000) {
      showFormError('Choose an iCalendar file up to 128 KB.');
      return;
    }
    void saveCalendar('/api/calendar/import', 'POST', { ics: await file.text() });
  }
});

function openDomainForm(kind, draft = null) {
  if (screen === 'inventory-form') stopInventoryScanner();
  domainDraft = draft;
  screen = `${kind}-form`;
  quickOpen = false;
  message = '';
  error = '';
  render();
}

async function saveDomain(path, method, fields, success, destination = screen) {
  if (domainSaving) return;
  domainSaving = true;
  const userId = me?.id;
  const view = screen;
  try {
    const response = await api(path, {
      method, body: JSON.stringify({ ...fields, csrf, mutationId: crypto.randomUUID() }),
    });
    if (me?.id !== userId || screen !== view) return;
    if (response.status === 401) return expireLocalSession();
    const result = response.status === 204 ? null : await response.json();
    if (!response.ok) throw Error(result.error || 'The change could not be saved.');
    if (path.startsWith('/api/maintenance')) maintenanceHistorySearch = null;
    if (path.startsWith('/api/vehicles')) vehicleHistorySearch = null;
    if (path.startsWith('/api/inventory')) inventoryHistorySearch = null;
    screen = destination;
    domainDraft = null;
    const successMessage = typeof success === 'function' ? success(result) : success;
    error = '';
    await loadData();
    if (me?.id !== userId || screen !== destination) return;
    if (error) return;
    message = successMessage;
    error = '';
    render();
  } catch (err) {
    if (me?.id === userId && screen === view) showFormError(err instanceof TypeError ? 'Reconnect to save this change.' : err.message);
  } finally {
    domainSaving = false;
  }
}

function budgetArchiveSearchPayload(filters, cursor = null) {
  const body = { query: filters.query || '', kind: filters.kind || 'all', limit: 50 };
  if (filters.startMonth) body.startMonth = filters.startMonth;
  if (filters.endMonth) body.endMonth = filters.endMonth;
  if (cursor) body.cursor = cursor;
  return body;
}

async function loadMoreBudgetArchives() {
  const search = budgetArchiveSearch;
  const cursor = search?.result?.nextCursor;
  if (!me || screen !== 'budget' || !search?.hasSearched || !cursor || search.loading || search.loadingMore) return;
  const memberId = me.id;
  const filters = search.filters;
  budgetArchiveSearch = { ...search, loadingMore: true, error: '' };
  render();
  try {
    const response = await api('/api/budget/archive-search', {
      method: 'POST', body: JSON.stringify(budgetArchiveSearchPayload(filters, cursor)),
    });
    if (me?.id !== memberId || screen !== 'budget' || budgetArchiveSearch?.filters !== filters) return;
    if (response.status === 401) return expireLocalSession();
    const page = await response.json();
    if (!response.ok) throw Error(page.error || 'Archived records could not be searched.');
    const prior = budgetArchiveSearch.result || { entries: [] };
    const seen = new Set(prior.entries.map(entry => `${entry.kind}:${entry.id}`));
    const entries = [...prior.entries, ...page.entries.filter(entry => !seen.has(`${entry.kind}:${entry.id}`))];
    budgetArchiveSearch = { ...budgetArchiveSearch, result: { ...page, entries }, loadingMore: false };
  } catch {
    if (me?.id !== memberId || screen !== 'budget' || budgetArchiveSearch?.filters !== filters) return;
    budgetArchiveSearch = { ...budgetArchiveSearch, loadingMore: false,
      error: 'Archived records could not be searched. Try again.' };
  }
  render();
}

app.addEventListener('click', event => {
  const controls = event.target.closest('button')?.dataset;
  if (!controls || !me) return;
  const enc = encodeURIComponent;
  if (controls.domainOpen) return openDomainForm(controls.domainOpen);
  if (controls.allowanceScheduleCancel) {
    const schedule = allowanceData?.schedules.find(item => item.id === controls.allowanceScheduleCancel);
    if (schedule && window.confirm('Cancel the scheduled allowance for ' + schedule.displayName + '?'))
      void saveDomain('/api/allowance/schedules/' + enc(schedule.id), 'DELETE',
        { expectedVersion: Number(controls.version) }, 'Scheduled allowance cancelled.', 'allowance');
    return;
  }
  if ('choreOrderMode' in controls) {
    routineOrderEditing = !routineOrderEditing;
    render();
    return;
  }
  if (controls.choreRoutineMove) {
    const order = [...(choreData?.routineOrder || ['morning', 'anytime', 'bedtime'])];
    const index = order.indexOf(controls.choreRoutineMove);
    const next = index + (controls.direction === 'up' ? -1 : 1);
    if (index >= 0 && next >= 0 && next < order.length && !domainSaving) {
      [order[index], order[next]] = [order[next], order[index]];
      void saveDomain('/api/chores/routines/order', 'PUT', {
        order, expectedVersion: choreData.routineOrderVersion,
      }, 'Routine order saved.', 'tasks');
    }
    return;
  }
  if (controls.choreHistoryMore) {
    void searchChoreHistory(choreHistorySearch?.filters || {}, controls.choreHistoryMore, true);
    return;
  }
  if (controls.choreStep) {
    choreDay = controls.choreStep === '0' ? householdDate(me.timezone) : shiftDay(choreDay, Number(controls.choreStep));
    void loadData();
  }
  if (controls.choreEdit) {
    const selected = choreData?.templates.find(entry => entry.id === controls.choreEdit);
    if (selected) openDomainForm('chore', selected);
  }
  if ('choreArchive' in controls && domainDraft && window.confirm('Archive this chore schedule?')) {
    void saveDomain(`/api/chores/${enc(domainDraft.id)}`, 'DELETE',
      { expectedVersion: domainDraft.version }, 'Chore schedule archived.', 'tasks');
  }
  if (controls.choreStepOccurrence) {
    if (choreStepSaving) return;
    const selected = [...(choreData?.scheduled || []), ...(dashboardData?.scheduledChores || []),
      ...(dashboardData?.scheduledOverdue || [])].find(entry => entry.id === controls.choreStepOccurrence);
    const step = selected?.checklist.find(entry => entry.id === controls.choreStepId);
    if (selected && step) {
      const view = screen;
      choreStepSaving = true;
      render();
      void saveDomain(`/api/chores/${enc(selected.choreId)}/steps/toggle`, 'POST', {
        date: selected.date, assignedTo: selected.assignedTo, stepId: step.id, checked: !step.checked,
        expectedVersion: step.version, expectedScheduleVersion: selected.scheduleVersion,
      }, step.checked ? 'Checklist step reopened.' : 'Checklist step completed.', 'tasks').finally(() => {
        choreStepSaving = false;
        if (screen === view) render();
      });
    }
  }
  if (controls.choreComplete) {
    const selected = [...(choreData?.scheduled || []), ...(dashboardData?.scheduledChores || []),
      ...(dashboardData?.scheduledOverdue || [])].find(entry => entry.id === controls.choreComplete);
    if (selected) void saveDomain(`/api/chores/${enc(selected.choreId)}/complete`, 'POST',
      { expectedVersion: selected.version, date: selected.date, assignedTo: selected.assignedTo, expectedScheduleVersion: selected.scheduleVersion },
      selected.approvalRequired ? 'Sent for approval.' : 'Chore completed.');
  }
  if (controls.choreReview) {
    const selected = choreData?.history.find(entry => entry.id === controls.choreReview)
      || choreHistorySearch?.entries.find(entry => entry.id === controls.choreReview);
    if (selected) void saveDomain(`/api/chores/occurrences/${enc(selected.id)}/review`, 'POST',
      { expectedVersion: selected.version, approved: controls.approve === 'true' }, 'Chore reviewed.');
  }
  if (controls.rewardEdit) {
    const selected = [...rewardData.rewards, ...rewardData.legacy].find(entry => entry.id === controls.rewardEdit);
    if (selected) openDomainForm('reward', selected);
  }
  if ('rewardArchive' in controls && domainDraft && window.confirm('Archive this reward?')) {
    void saveDomain(`/api/rewards/${enc(domainDraft.id)}`, 'DELETE',
      { expectedVersion: domainDraft.version }, 'Reward archived.', 'rewards');
  }
  if (controls.rewardRequest) {
    const selected = rewardData.rewards.find(entry => entry.id === controls.rewardRequest);
    if (selected) void saveDomain(`/api/rewards/${enc(selected.id)}/request`, 'POST',
      { expectedVersion: selected.version }, 'Reward requested.');
  }
  if (controls.rewardReview) {
    const selected = rewardData.requests.find(entry => entry.id === controls.rewardReview);
    if (selected) void saveDomain(`/api/rewards/redemptions/${enc(selected.id)}/review`, 'POST',
      { expectedVersion: selected.version, approved: controls.approve === 'true' }, 'Redemption reviewed.');
  }
});

app.addEventListener('change', event => {
  if (event.target.id === 'chore-date' && event.target.value) {
    choreDay = event.target.value;
    void loadData();
  }
});

app.addEventListener('click', event => {
  const button = event.target.closest('button[data-plan-add-day],button[data-plan-remove-day]');
  if (!button) return;
  const form = button.closest('.devotional-plan-edit-form');
  const list = form?.querySelector('[data-plan-day-list]');
  if (!list) return;
  event.preventDefault();
  if (button.matches('[data-plan-add-day]')) {
    const count = list.querySelectorAll('[data-plan-day]').length;
    if (count >= 365) return;
    list.insertAdjacentHTML('beforeend', planDayField(null, count + 1));
    form.querySelector('[data-plan-add-day]').disabled = count + 1 >= 365;
    return;
  }
  if (list.querySelectorAll('[data-plan-day]').length <= 1) return;
  button.closest('[data-plan-day]')?.remove();
  const remaining = [...list.querySelectorAll('[data-plan-day]')];
  remaining.forEach((day, index) => {
    const number = index + 1;
    day.querySelector('legend').textContent = `Day ${number}`;
    day.querySelector('[data-plan-remove-day]').setAttribute('aria-label', `Remove day ${number}`);
  });
  form.querySelector('[data-plan-add-day]').disabled = false;
});

app.addEventListener('submit', event => {
  const form = event.target;
  if (!['chore-form', 'reward-form'].includes(form.id)) return;
  event.preventDefault();
  const source = new FormData(form);
  const fields = { ...Object.fromEntries(source), points: Number(source.get('points')), expectedVersion: domainDraft?.version };
  const isChore = form.id === 'chore-form';
  if (isChore) {
    fields.approvalRequired = source.has('approvalRequired');
    fields.assignees = source.getAll('assignees');
    fields.checklist = String(source.get('checklist') || '').split('\n').map(value => value.trim()).filter(Boolean);
  }
  const base = isChore ? '/api/chores' : '/api/rewards';
  const path = domainDraft ? `${base}/${encodeURIComponent(domainDraft.id)}` : base;
  void saveDomain(path, domainDraft ? 'PUT' : 'POST', fields, isChore ? 'Chore saved.' : 'Reward saved.',
    isChore ? 'tasks' : 'rewards');
});

async function openMeal(draft = null) {
  const userId = me?.id;
  const view = screen;
  if (!recipeData) {
    try {
      const response = await api('/api/recipes');
      if (me?.id !== userId || screen !== view) return;
      if (response.status === 401) return expireLocalSession();
      if (!response.ok) throw Error('Recipes could not be loaded.');
      const data = await response.json();
      if (me?.id !== userId || screen !== view) return;
      recipeData = data.recipes;
    } catch (err) {
      if (me?.id === userId && screen === view) showFormError(err.message);
      return;
    }
  }
  openDomainForm('meal', draft);
}

function applyRecipeFilters() {
  const query = recipeQuery.trim().toLocaleLowerCase();
  let matches = 0;
  for (const card of app.querySelectorAll('.recipe-card')) {
    const tags = JSON.parse(card.dataset.recipeTags || '[]');
    const visible = (!query || card.dataset.recipeSearch.includes(query)) && (!recipeTag || tags.includes(recipeTag));
    card.hidden = !visible;
    if (visible) matches++;
  }
  const empty = $('#recipe-empty');
  if (empty) empty.hidden = !!recipeData?.length;
  const noResults = $('#recipe-no-results');
  if (noResults) noResults.hidden = !recipeData?.length || matches > 0;
}

app.addEventListener('click', event => {
  const actions = event.target.closest('button')?.dataset;
  if (!actions || !me) return;
  if (actions.mealDate) void openMeal({ day: actions.mealDate, slot: actions.mealSlot });
  if (actions.mealStep) {
    mealDate = actions.mealStep === '0' ? householdDate(me.timezone) : shiftDay(mealDate, Number(actions.mealStep));
    void loadData();
  }
  if (actions.mealEdit) {
    const selected = mealData.meals.find(item => item.id === actions.mealEdit);
    if (selected) void openMeal(selected);
  }
  if (actions.recipeEdit) {
    const selected = recipeData.find(item => item.id === actions.recipeEdit);
    if (selected) openDomainForm('recipe', selected);
  }
  if (actions.recipeFavorite) {
    const selected = recipeData?.find(item => item.id === actions.recipeFavorite);
    if (selected) void saveDomain(`/api/recipes/${encodeURIComponent(selected.id)}/favorite`, 'POST', {
      favorite: !selected.favorite, expectedVersion: selected.favoriteVersion,
    }, selected.favorite ? 'Removed from favorites.' : 'Added to favorites.', 'recipes');
  }
  if (actions.recipePlan) {
    const selected = recipeData.find(item => item.id === actions.recipePlan);
    if (selected) void openMeal({ recipe_id: selected.id, servings: selected.servings });
  }
  if ('cookingOpen' in actions) {
    const card = event.target.closest('.recipe-card');
    const panel = card?.querySelector('[data-cooking-panel]');
    if (card && panel) {
      updateRecipeIngredientDisplay(card);
      rememberRecipeDisplayPreference(card);
      panel.hidden = false;
      card.classList.add('is-cooking');
      card.closest('.recipes-view')?.classList.add('cooking-open');
      card.closest('#recipe-list')?.classList.add('cooking-open');
      panel.querySelector('[data-cooking-close]')?.focus();
    }
  }
  if ('cookingClose' in actions) {
    const card = event.target.closest('.recipe-card');
    const panel = card?.querySelector('[data-cooking-panel]');
    if (card && panel) {
      panel.hidden = true;
      card.classList.remove('is-cooking');
      card.closest('.recipes-view')?.classList.remove('cooking-open');
      card.closest('#recipe-list')?.classList.remove('cooking-open');
      card.querySelector('[data-cooking-open]')?.focus();
    }
  }
  if ('mealArchive' in actions && domainDraft?.id && window.confirm('Remove this meal from the plan?')) {
    void saveDomain(`/api/meals/${encodeURIComponent(domainDraft.id)}`, 'DELETE',
      { expectedVersion: domainDraft.version }, 'Meal removed.', 'meals');
  }
  if ('recipeArchive' in actions && domainDraft?.id && window.confirm('Archive this recipe?')) {
    void saveDomain(`/api/recipes/${encodeURIComponent(domainDraft.id)}`, 'DELETE',
      { expectedVersion: domainDraft.version }, 'Recipe archived.', 'recipes');
  }
  const ingredientList = document.querySelector('#ingredient-list');
  if ('ingredientAdd' in actions && ingredientList && ingredientList.childElementCount < 60) {
    ingredientList.insertAdjacentHTML('beforeend', ingredientFields());
    ingredientList.lastElementChild.querySelector('input').focus();
  }
  if ('ingredientRemove' in actions && ingredientList?.childElementCount > 1) {
    event.target.closest('.ingredient-fields')?.remove();
  }
});

app.addEventListener('input', event => {
  if (event.target.id === 'recipe-search') {
    recipeQuery = event.target.value;
    applyRecipeFilters();
  }
  if (event.target.matches('input[data-recipe-scale]')) {
    const card = event.target.closest('.recipe-card');
    updateRecipeIngredientDisplay(card);
    rememberRecipeDisplayPreference(card);
  }
});

function updateRecipeIngredientDisplay(card) {
  const scale = Number(card?.querySelector('[data-recipe-scale]')?.dataset.recipeScale);
  const requested = Number(card?.querySelector('[data-recipe-scale]')?.value);
  if (!Number.isInteger(scale) || !Number.isInteger(requested) || requested < 1 || requested > 1000) return;
  const system = card.querySelector('[data-recipe-unit-system]')?.value || 'saved';
  for (const ingredient of card.querySelectorAll('[data-recipe-ingredient]')) {
    ingredient.textContent = formatRecipeIngredient(ingredient.dataset.baseQuantity, ingredient.dataset.baseUnit,
      requested, scale, system);
  }
}

function rememberRecipeDisplayPreference(card) {
  const recipeId = card?.dataset.recipeId;
  const servings = Number(card?.querySelector('[data-recipe-scale]')?.value);
  const unitSystem = card?.querySelector('[data-recipe-unit-system]')?.value;
  if (!me?.id || !recipeId || !Number.isInteger(servings) || servings < 1 || servings > 1000
      || !['saved', 'us', 'metric'].includes(unitSystem)) return;
  recipeDisplayPreferences.set(`${me.id}:${recipeId}`, { servings, unitSystem });
}

app.addEventListener('change', event => {
  if (event.target.matches('select[data-recipe-unit-system]')) {
    const card = event.target.closest('.recipe-card');
    updateRecipeIngredientDisplay(card);
    rememberRecipeDisplayPreference(card);
  }
  if (event.target.matches('input[data-cooking-step]')) {
    const panel = event.target.closest('[data-cooking-panel]');
    const total = panel.querySelectorAll('input[data-cooking-step]').length;
    const complete = panel.querySelectorAll('input[data-cooking-step]:checked').length;
    const progress = panel.querySelector('[data-cooking-progress]');
    if (progress) progress.textContent = `${complete} of ${total} steps complete`;
  }
  if (event.target.id === 'recipe-tag') {
    recipeTag = event.target.value;
    applyRecipeFilters();
  }
  if (event.target.form?.id === 'grocery-sync-form') groceryList = event.target.value;
  if (event.target.name === 'recipeId' && event.target.form?.id === 'meal-form') {
    const count = event.target.selectedOptions[0]?.dataset.servings;
    if (count) event.target.form.elements.servings.value = count;
  }
});

app.addEventListener('submit', event => {
  const form = event.target;
  if (!['meal-form', 'recipe-form', 'grocery-sync-form'].includes(form.id)) return;
  event.preventDefault();
  const source = new FormData(form);
  if (form.id === 'grocery-sync-form') {
    void saveDomain('/api/meals/groceries', 'POST', { date: mealData.weekStart, listId: source.get('listId') },
      result => `Groceries synced. ${result.created} added, ${result.updated} updated, ${result.removed} removed.`);
    return;
  }
  const isRecipe = form.id === 'recipe-form';
  const fields = {
    title: source.get('title'), details: source.get('details'), servings: Number(source.get('servings')),
    expectedVersion: domainDraft?.version,
  };
  if (isRecipe) {
    fields.instructions = source.get('instructions');
    fields.tags = String(source.get('tags') || '').split(',').map(value => value.trim()).filter(Boolean);
    fields.ingredients = [...form.querySelectorAll('.ingredient-fields')].map(row =>
      Object.fromEntries([...row.querySelectorAll('input')].map(input => [input.name, input.value])));
  } else {
    Object.assign(fields, { date: source.get('date'), slot: source.get('slot'), recipeId: source.get('recipeId'),
      leftover: source.get('leftover') === 'on' });
  }
  const base = isRecipe ? '/api/recipes' : '/api/meals';
  const path = domainDraft?.id ? `${base}/${encodeURIComponent(domainDraft.id)}` : base;
  if (!isRecipe) mealDate = fields.date;
  void saveDomain(path, domainDraft?.id ? 'PUT' : 'POST', fields, isRecipe ? 'Recipe saved.' : 'Meal saved.',
    isRecipe ? 'recipes' : 'meals');
});

app.addEventListener('change', event => {
  if (event.target.form?.id === 'six-form' && event.target.name === 'kind') {
    const fields = document.querySelector('#six-attachment-field');
    const recipeHelp = document.querySelector('#six-recipe-import-help');
    fields.hidden = !['recipe','document','calendar'].includes(event.target.value);
    if (fields.hidden) fields.querySelector('input').value = '';
    if (recipeHelp) recipeHelp.hidden = event.target.value !== 'recipe';
  }
});

app.addEventListener('click', event => {
  const control = event.target.closest('[data-six-decision], [data-six-refresh]');
  if (!control || !me) return;
  if ('sixRefresh' in control.dataset) {
    void loadData();
    return;
  }
  const job = sixData?.jobs.find(entry => entry.id === control.dataset.sixDecision);
  if (job) void saveDomain(`/api/six/${encodeURIComponent(job.id)}/decision`, 'POST',
    { expectedVersion: job.version, confirm: control.dataset.sixConfirm === 'true' }, 'Proposal reviewed.');
});

function fileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

async function assistantImageForInference(file) {
  let image;
  if (typeof createImageBitmap === 'function') {
    image = await createImageBitmap(file);
  } else {
    const url = URL.createObjectURL(file);
    image = await new Promise((resolve, reject) => {
      const element = new Image();
      element.onload = () => resolve({ width: element.naturalWidth, height: element.naturalHeight,
        source: element, close: () => URL.revokeObjectURL(url) });
      element.onerror = () => { URL.revokeObjectURL(url); reject(new Error('Image could not be read.')); };
      element.src = url;
    });
  }
  try {
    if (!image.width || !image.height || image.width * image.height > 40_000_000) {
      throw new Error('Image is too large to process.');
    }
    const scale = Math.min(1, 640 / Math.max(image.width, image.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    const context = canvas.getContext('2d');
    if (!context) throw new Error('Image could not be prepared.');
    context.fillStyle = '#ffffff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    if (image.source) context.drawImage(image.source, 0, 0, canvas.width, canvas.height);
    else context.drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve, reject) => canvas.toBlob(value =>
      value ? resolve(value) : reject(new Error('Image could not be prepared.')), 'image/jpeg', 0.82));
    if (blob.size > 550_000) throw new Error('Choose a smaller image.');
    return blob;
  } finally {
    image.close?.();
  }
}

app.addEventListener('submit', async event => {
  const form = event.target;
  if (form.matches('[data-six-edit]')) {
    event.preventDefault();
    const jobId = form.dataset.sixEdit;
    const job = sixData?.jobs.find(entry => entry.id === jobId);
    const version = Number(form.dataset.sixVersion);
    if (!job || job.version !== version || job.state !== 'proposal') {
      showFormError('This proposal changed. Refresh Six and review the latest version.');
      return;
    }
    const source = new FormData(form);
    const kind = form.dataset.sixKind;
    const current = job.result.data;
    let data;
    if (kind === 'grocery') {
      data = { items: current.items.flatMap((item, index) => source.has(`itemInclude_${index}`) ? [{
        title: source.get(`itemTitle_${index}`), quantity: source.get(`itemQuantity_${index}`),
        category: source.get(`itemCategory_${index}`),
      }] : []) };
    } else if (kind === 'calendar') {
      data = { events: current.events.map((item, index) => ({
        title: source.get(`eventTitle_${index}`), details: source.get(`eventDetails_${index}`),
        start: source.get(`eventStart_${index}`), end: source.get(`eventEnd_${index}`),
        allDay: source.has(`eventAllDay_${index}`), category: source.get(`eventCategory_${index}`),
        calendarId: source.get(`eventCalendar_${index}`), timezone: source.get(`eventTimezone_${index}`),
        assignedTo: source.get(`eventAssignee_${index}`),
      })) };
    } else if (kind === 'chore') {
      data = {
        title: source.get('choreTitle'), details: source.get('choreDetails'), start: source.get('choreStart'),
        repeat: source.get('choreRepeat'), routine: source.get('choreRoutine'), points: Number(source.get('chorePoints')),
        approvalRequired: source.has('choreApproval'), assignees: source.getAll('choreAssignee'),
        ...(Array.isArray(current.checklist) ? { checklist: current.checklist } : {}),
      };
    } else if (kind === 'recipe') {
      data = {
        title: source.get('recipeTitle'), details: source.get('recipeDetails'), servings: Number(source.get('recipeServings')),
        instructions: source.get('recipeInstructions'), tags: String(source.get('recipeTags') || '').split(',').map(value => value.trim()).filter(Boolean),
        ingredients: current.ingredients.flatMap((item, index) => source.has(`ingredientInclude_${index}`) ? [{
          name: source.get(`ingredientName_${index}`), quantity: source.get(`ingredientQuantity_${index}`),
          unit: source.get(`ingredientUnit_${index}`), category: source.get(`ingredientCategory_${index}`),
        }] : []),
      };
    } else if (kind === 'meal') {
      data = { title: source.get('mealTitle'), date: source.get('mealDate'), slot: source.get('mealSlot'),
        recipeId: source.get('mealRecipeId'), servings: Number(source.get('mealServings')),
        details: source.get('mealDetails') };
    } else if (kind === 'inventory') {
      data = { title: source.get('inventoryTitle'), location: source.get('inventoryLocation'),
        quantity: source.get('inventoryQuantity'), unit: source.get('inventoryUnit'),
        threshold: source.get('inventoryThreshold'), expiresOn: source.get('inventoryExpiresOn'),
        barcode: source.get('inventoryBarcode'), details: source.get('inventoryDetails') };
    } else if (kind === 'maintenance') {
      data = { title: source.get('maintenanceTitle'), category: source.get('maintenanceCategory'),
        assetTitle: source.get('maintenanceAssetTitle'), location: source.get('maintenanceLocation'),
        dueOn: source.get('maintenanceDueOn'), frequency: source.get('maintenanceFrequency'),
        intervalCount: Number(source.get('maintenanceInterval')), season: source.get('maintenanceSeason'),
        assignedTo: source.get('maintenanceAssignedTo'), estimatedCostCents: Number(source.get('maintenanceEstimatedCost')),
        instructions: source.get('maintenanceInstructions'), assetNotes: source.get('maintenanceNotes') };
    }
    if (!data) return;
    void saveDomain(`/api/six/${encodeURIComponent(jobId)}/proposal`, 'POST', {
      expectedVersion: version, proposal: { kind, data },
    }, 'Proposal edits saved.', 'six');
    return;
  }
  if (form.id !== 'six-form') return;
  event.preventDefault();
  const source = new FormData(form);
  const kind = source.get('kind');
  const text = source.get('text');
  const file = form.elements.attachment.files[0];
  const payload = { kind, text };
  if (file) {
    if (file.size > 550000) {
      showFormError('Choose a document or image under 550 KB.');
      return;
    }
    try {
      if (file.type === 'image/png' || file.type === 'image/jpeg') {
        const image = await assistantImageForInference(file);
        Object.assign(payload, { attachment: await fileAsBase64(image), fileType: 'image/jpeg' });
      } else {
        Object.assign(payload, { attachment: await fileAsBase64(file), fileType: file.type });
      }
    } catch {
      showFormError('This attachment could not be read.');
      return;
    }
  }
  if (screen === 'six') {
    document.activeElement?.blur();
    void saveDomain('/api/six', 'POST', payload, 'Request queued.');
  }
});

app.addEventListener('change', event => {
  if (event.target.id === 'inventory-location') {
    inventoryLocation = event.target.value;
    void loadData();
  }
});

app.addEventListener('click', event => {
  const actions = event.target.closest('button')?.dataset;
  if (!actions || screen !== 'inventory' && screen !== 'inventory-form') return;
  if ('barcodeScan' in actions) {
    void beginInventoryBarcodeScan();
    return;
  }
  if ('barcodeStop' in actions) {
    stopInventoryScanner('Camera stopped. Enter the barcode manually.');
    return;
  }
  if (actions.inventoryEdit) {
    const item = inventoryData.items.find(entry => entry.id === actions.inventoryEdit);
    if (item) openDomainForm('inventory', item);
  }
  if ('inventoryArchive' in actions && domainDraft?.id && window.confirm('Archive this stock item?')) {
    void saveDomain(`/api/inventory/${encodeURIComponent(domainDraft.id)}`, 'DELETE',
      { expectedVersion: domainDraft.version }, 'Stock item archived.', 'inventory');
  }
});

app.addEventListener('submit', event => {
  const form = event.target;
  if (form.id !== 'inventory-form' && !form.dataset.stockItem) return;
  event.preventDefault();
  if (form.id === 'inventory-form') stopInventoryScanner();
  const fields = Object.fromEntries(new FormData(form));
  if (form.dataset.stockItem) {
    const item = inventoryData.items.find(entry => entry.id === form.dataset.stockItem);
    if (item) {
      document.activeElement?.blur();
      void saveDomain(`/api/inventory/${encodeURIComponent(item.id)}/stock`, 'POST',
        { ...fields, expectedVersion: item.version }, 'Stock updated.');
    }
    return;
  }
  const path = domainDraft?.id ? `/api/inventory/${encodeURIComponent(domainDraft.id)}` : '/api/inventory';
  if (inventoryLocation) inventoryLocation = fields.location;
  void saveDomain(path, domainDraft?.id ? 'PUT' : 'POST',
    { ...fields, expectedVersion: domainDraft?.version }, 'Stock item saved.', 'inventory');
});

function setBarcodeControls(scanning) {
  const scan = $('#inventory-form [data-barcode-scan]');
  const stop = $('#inventory-form [data-barcode-stop]');
  if (scan) scan.disabled = scanning;
  if (stop) stop.disabled = !scanning;
}

function stopInventoryScanner(status = '') {
  inventoryScanSequence++;
  const scanner = inventoryScanner;
  inventoryScanner = null;
  scanner?.stop();
  setBarcodeControls(false);
  if (status) {
    const message = $('#inventory-barcode-status');
    if (message) message.textContent = status;
  }
}

async function beginInventoryBarcodeScan() {
  if (screen !== 'inventory-form') return;
  stopInventoryScanner();
  const sequence = inventoryScanSequence;
  const video = $('#inventory-barcode-preview');
  const message = $('#inventory-barcode-status');
  if (!video || !message) return;
  setBarcodeControls(true);
  message.textContent = 'Requesting camera access. You can stop scanning at any time.';
  try {
    const scanner = await startBarcodeScanner(video, {
      onResult: value => {
        if (sequence !== inventoryScanSequence || screen !== 'inventory-form') return;
        $('#inventory-form input[name="barcode"]').value = value;
        inventoryScanner = null;
        setBarcodeControls(false);
        message.textContent = 'Barcode captured. Save the item to keep it.';
      },
      onError: () => {
        if (sequence !== inventoryScanSequence || screen !== 'inventory-form') return;
        inventoryScanner = null;
        setBarcodeControls(false);
        message.textContent = 'Camera scanning stopped. Enter the barcode manually.';
      },
    });
    if (sequence !== inventoryScanSequence || screen !== 'inventory-form') {
      scanner.stop();
      return;
    }
    inventoryScanner = scanner;
    message.textContent = 'Camera ready. Hold a barcode in view or stop scanning.';
  } catch {
    if (sequence !== inventoryScanSequence || screen !== 'inventory-form') return;
    setBarcodeControls(false);
    message.textContent = 'Barcode scanning is unavailable or permission was denied. Enter the barcode manually.';
  }
}

window.addEventListener('pagehide', () => stopInventoryScanner());

function currencyToCents(value) {
  const text = String(value || '0').trim();
  if (!/^\d{1,9}(?:\.\d{1,2})?$/.test(text)) throw Error('Enter a cost with up to two decimal places.');
  const [whole, fraction = ''] = text.split('.');
  return Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
}
function optionalInteger(value) { return value === '' ? null : Number(value); }

app.addEventListener('submit', event => {
  const form = event.target;
  if (!['maintenance-form','maintenance-complete-form','vehicle-form','vehicle-service-form'].includes(form.id)) return;
  event.preventDefault();
  try {
    const source = Object.fromEntries(new FormData(form));
    if (form.id === 'maintenance-form') {
      const id = form.dataset.recordId;
      const fields = { ...source, intervalCount: Number(source.intervalCount), estimatedCostCents: currencyToCents(source.estimatedCost), expectedVersion: id ? Number(form.dataset.version) : undefined };
      delete fields.estimatedCost;
      void saveDomain(id ? `/api/maintenance/${encodeURIComponent(id)}` : '/api/maintenance', id ? 'PUT' : 'POST', fields, 'Maintenance schedule saved.', 'maintenance');
    } else if (form.id === 'maintenance-complete-form') {
      const id = form.dataset.recordId;
      void saveDomain(`/api/maintenance/${encodeURIComponent(id)}/complete`, 'POST', {
        expectedVersion: Number(form.dataset.version), performedOn: source.performedOn,
        costCents: currencyToCents(source.cost), notes: source.notes,
      }, 'Maintenance completion saved.', 'maintenance');
    } else if (form.id === 'vehicle-form') {
      const id = form.dataset.recordId;
      const fields = { ...source, year: Number(source.year), odometer: Number(source.odometer), expectedVersion: id ? Number(form.dataset.version) : undefined };
      void saveDomain(id ? `/api/vehicles/${encodeURIComponent(id)}` : '/api/vehicles', id ? 'PUT' : 'POST', fields, 'Vehicle profile saved.', 'vehicles');
    } else {
      void saveDomain('/api/vehicles/services', 'POST', {
        vehicleId: form.dataset.vehicleId, serviceType: source.serviceType, performedOn: source.performedOn,
        odometer: Number(source.odometer), dueOn: source.dueOn || null,
        dueOdometer: optionalInteger(source.dueOdometer), intervalMonths: optionalInteger(source.intervalMonths),
        intervalMiles: optionalInteger(source.intervalMiles), costCents: currencyToCents(source.cost), notes: source.notes,
      }, 'Vehicle service saved.', 'vehicles');
    }
  } catch (err) {
    showFormError(err.message || 'Check the form and try again.');
  }
});

app.addEventListener('click', event => {
  const actions = event.target.closest('button')?.dataset;
  if (!actions || !me) return;
  if ('wallFullscreen' in actions) {
    if (document.fullscreenElement) void document.exitFullscreen?.().catch(() => {});
    else void app.requestFullscreen?.().catch(() => {});
  }
  if ('announcementExpired' in actions) {
    showExpired = !showExpired;
    void loadData();
  }
  if (actions.announcementEdit) {
    const item = announcementData.items.find(entry => entry.id === actions.announcementEdit);
    if (item) openDomainForm('announcement', item);
  }
  if (actions.announcementAck) {
    const item = announcementData.items.find(entry => entry.id === actions.announcementAck);
    if (item) void saveDomain(`/api/announcements/${encodeURIComponent(item.id)}/ack`, 'POST',
      { expectedVersion: item.version }, 'Announcement acknowledged.');
  }
  if ('announcementArchive' in actions && domainDraft && window.confirm('Archive this announcement?')) {
    void saveDomain(`/api/announcements/${encodeURIComponent(domainDraft.id)}`, 'DELETE',
      { expectedVersion: domainDraft.version }, 'Announcement archived.', 'announcements');
  }
});
app.addEventListener('click', event => {
  if (screen !== 'photos') return;
  const button = event.target.closest('button[data-photo-archive]');
  if (!button || !window.confirm('Archive this photo?')) return;
  void saveDomain(`/api/photos/${encodeURIComponent(button.dataset.photoArchive)}`, 'DELETE',
    { expectedVersion: Number(button.dataset.version) }, 'Photo archived.');
});
app.addEventListener('submit', async event => {
  const form = event.target;
  if (!form.matches('.photo-form, #photo-search')) return;
  event.preventDefault();
  if (screen !== 'photos') return;
  document.activeElement?.blur();
  const fields = Object.fromEntries(new FormData(form));
  if (form.id === 'photo-search') {
    photoQuery = String(fields.q || '').trim();
    photoAlbum = String(fields.album || '');
    photoFavoritesOnly = !!form.elements.favoritesOnly.checked;
    await loadData();
    return;
  }
  if (form.matches('[data-photo-edit]')) {
    fields.expectedVersion = Number(fields.expectedVersion);
    fields.displayAllowed = form.elements.displayAllowed.checked;
    fields.favorite = form.elements.favorite.checked;
    void saveDomain(`/api/photos/${encodeURIComponent(form.dataset.photoEdit)}`, 'PUT', fields, 'Photo details saved.');
    return;
  }
  if (form.id === 'photo-preferences-form') {
    fields.intervalSeconds = Number(fields.intervalSeconds);
    fields.expectedVersion = Number(fields.expectedVersion);
    void saveDomain('/api/photos/preferences', 'PUT', fields, 'Slideshow settings saved.');
    return;
  }
  if (form.id !== 'photo-upload' || domainSaving) return;
  const files = [...(form.elements.files.files || [])];
  if (!files.length) return showFormError('Choose at least one photo.');
  if (files.length > 20) return showFormError('Upload up to 20 photos at a time.');
  if (files.some(file => file.size < 1 || file.size > (['video/mp4', 'video/webm'].includes(file.type) ? 25 : 10) * 1024 * 1024)) {
    return showFormError('Choose photos up to 10 MB or videos up to 25 MB each.');
  }
  const accessScope = String(fields.accessScope || 'household');
  const displayAllowed = form.elements.displayAllowed.checked;
  if (displayAllowed && accessScope !== 'household') return showFormError('Adults-only photos cannot appear on the household display.');
  const fingerprint = JSON.stringify([files.map(file => [file.name, file.size, file.lastModified, file.type]),
    fields.album, fields.caption, accessScope, displayAllowed]);
  let pending = photoUploadRequests.get(form);
  if (!pending || pending.fingerprint !== fingerprint) {
    pending = { fingerprint, mutationIds: files.map(() => crypto.randomUUID()) };
    photoUploadRequests.set(form, pending);
  }
  domainSaving = true;
  const userId = me?.id;
  try {
    for (let index = 0; index < files.length; index += 1) {
      const file = files[index];
      const thumbnail = await createThumbnail(file);
      const metadata = { album: String(fields.album || ''), caption: String(fields.caption || ''), accessScope,
        displayAllowed, originalName: file.name, contentType: file.type, fileSize: file.size, thumbnailSize: thumbnail.size };
      const body = new Blob([JSON.stringify(metadata), '\n', file, thumbnail], { type: 'application/octet-stream' });
      const response = await fetch('/api/photos', { method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/octet-stream', 'X-CSRF-Token': csrf,
          'X-Mutation-Id': pending.mutationIds[index] }, body });
      if (me?.id !== userId || screen !== 'photos') return;
      if (response.status === 401) return expireLocalSession();
      const result = await response.json();
      if (!response.ok) throw Error(result.error || 'The photo could not be uploaded.');
    }
    message = files.length === 1 ? (files[0].type.startsWith('video/') ? 'Video uploaded.' : 'Photo uploaded.')
      : `${files.length} media items uploaded.`;
    error = '';
    form.reset();
    photoUploadRequests.delete(form);
    await loadData();
  } catch (err) {
    if (me?.id === userId && screen === 'photos') showFormError(err instanceof TypeError ? 'Reconnect to upload these photos.' : err.message);
  } finally {
    domainSaving = false;
  }
});
app.addEventListener('submit', event => {
  const form = event.target;
  if (form.id !== 'announcement-form') return;
  event.preventDefault();
  const source = new FormData(form);
  const path = domainDraft ? `/api/announcements/${encodeURIComponent(domainDraft.id)}` : '/api/announcements';
  void saveDomain(path, domainDraft ? 'PUT' : 'POST', { ...Object.fromEntries(source), memberIds: source.getAll('memberIds'),
    clearInactiveTargets: source.has('clearInactiveTargets'),
    pinned: source.has('pinned'), expectedVersion: domainDraft?.version }, 'Announcement published.', 'announcements');
});

setInterval(() => {
  if (screen === 'wall' && me) {
    if (!navigator.onLine) render();
    else void loadData();
  }
}, 30_000);

app.addEventListener('click', event => {
  const control = event.target.closest('button[data-habit-check],button[data-habit-edit],button[data-habit-archive]');
  if (!control || !me) return;
  const actions = control.dataset;
  if ('habitArchive' in actions && domainDraft?.id && window.confirm('Archive this habit?')) {
    void saveDomain(`/api/habits/${encodeURIComponent(domainDraft.id)}`, 'DELETE',
      { expectedVersion: domainDraft.version }, 'Habit archived.', 'habits');
    return;
  }
  const selected = habitsData?.habits.find(item => item.id === (actions.habitCheck || actions.habitEdit));
  if (!selected) return;
  if (actions.habitEdit) openDomainForm('habit', selected);
  else void saveDomain(`/api/habits/${encodeURIComponent(selected.id)}/check`, 'POST',
    { expectedVersion: selected.version, date: habitsData.date }, 'Habit checked in.');
});

app.addEventListener('submit', async event => {
  const form = event.target;
  if (!['habit-form','allowance-form','allowance-schedule-form','today-preferences-form','wall-display-preferences-form'].includes(form.id)) return;
  event.preventDefault();
  const data = Object.fromEntries(new FormData(form));
  if (form.id === 'today-preferences-form') {
    const payload = { csrf, mutationId: crypto.randomUUID(),
      expectedVersion: dashboardPreferences?.version || 0,
      visibleSections: new FormData(form).getAll('visibleSections'),
      sectionOrder: [...form.querySelectorAll('[data-today-order]')].map(row => row.dataset.todayOrder) };
    try {
      const response = await api('/api/dashboard/preferences', { method: 'PUT', body: JSON.stringify(payload) });
      const result = await response.json();
      if (!response.ok) throw Error(result.error || 'Today dashboard preferences could not be saved.');
      dashboardPreferences = result;
      message = 'Today dashboard sections saved.';
      error = '';
      markFormClean(form);
      document.activeElement?.blur();
      await loadData();
    } catch (err) { error = err.message; render(); }
    return;
  }
  if (form.id === 'wall-display-preferences-form') {
    const payload = { csrf, mutationId: crypto.randomUUID(),
      expectedVersion: wallDisplayPreferences?.version || 0,
      enabledWidgets: new FormData(form).getAll('enabledWidgets'),
      showClock: form.elements.showClock.checked,
      showCalendar: form.elements.showCalendar.checked,
      screensaverEnabled: form.elements.screensaverEnabled.checked,
      displayStart: data.displayStart || null, displayEnd: data.displayEnd || null,
      quietStart: data.quietStart || null, quietEnd: data.quietEnd || null };
    try {
      const response = await api('/api/dashboard/display-preferences', { method: 'PUT', body: JSON.stringify(payload) });
      const result = await response.json();
      if (!response.ok) throw Error(result.error || 'Household display settings could not be saved.');
      wallDisplayPreferences = result;
      message = 'Household display settings saved.';
      error = '';
      markFormClean(form);
      document.activeElement?.blur();
      await loadData();
    } catch (err) { error = err.message; render(); }
    return;
  }
  if (form.id === 'allowance-schedule-form') {
    document.activeElement?.blur();
    void saveDomain('/api/allowance/schedules', 'POST', data, 'Allowance schedule saved.', 'allowance');
    return;
  }
  if (form.id === 'allowance-form') {
    const wallet = allowanceData?.wallets.find(entry => entry.id === data.memberId);
    if (!wallet) return;
    document.activeElement?.blur();
    void saveDomain('/api/allowance', 'POST', { ...data, expectedVersion: wallet.version }, 'Allowance recorded.');
    return;
  }
  const id = domainDraft?.id;
  const weekdays = new FormData(form).getAll('weekdays').map(Number);
  const fields = { ...data, weekdays, memberId: domainDraft?.member_id || data.memberId || me.id,
    expectedVersion: domainDraft?.version };
  if (data.intervalDays) fields.intervalDays = Number(data.intervalDays);
  void saveDomain(id ? `/api/habits/${encodeURIComponent(id)}` : '/api/habits', id ? 'PUT' : 'POST',
    fields,
    'Habit saved.', 'habits');
});

app.addEventListener('change', event => {
  if (!event.target.matches('#habit-form [name="frequency"]')) return;
  const weekdays = document.querySelector('#habit-form .weekday-picks');
  const interval = document.querySelector('#habit-form .habit-interval-fields');
  if (!weekdays || !interval) return;
  const weekly = event.target.value === 'weekly';
  const custom = event.target.value === 'interval';
  weekdays.hidden = !weekly;
  weekdays.disabled = !weekly;
  interval.hidden = !custom;
  interval.disabled = !custom;
});

async function saveShopping(path, method, fields) {
  const memberId = me?.id;
  try {
    const response = await api(path, {
      method, body: JSON.stringify({ ...fields, csrf, mutationId: crypto.randomUUID() }),
    });
    if (me?.id !== memberId || screen !== 'shopping') return;
    if (response.status === 401) return expireLocalSession();
    const result = response.status === 204 ? null : await response.json();
    if (!response.ok) throw Error(result.error || 'The shopping change could not be saved.');
    editingShoppingItem = null;
    if (path.endsWith('/lists')) shoppingList = result.id;
    message = 'Shopping list updated.';
    error = '';
    document.activeElement?.blur();
    await loadData();
  } catch (err) {
    if (me?.id !== memberId || screen !== 'shopping') return;
    showFormError(err instanceof TypeError ? 'Reconnect to change this shopping list.' : err.message);
  }
}

app.addEventListener('change', async event => {
  if (event.target.id !== 'shopping-list') return;
  shoppingList = event.target.value;
  editingShoppingItem = null;
  await loadData();
});
app.addEventListener('click', event => {
  const control = event.target.closest('[data-shopping-mode], [data-shopping-edit], [data-shopping-cancel], [data-shopping-delete]');
  if (!control) return;
  if ('shoppingDelete' in control.dataset) {
    const item = editingShoppingItem;
    if (item && window.confirm(`Delete ${item.title} from this shopping list?`)) {
      void saveShopping(`/api/shopping/items/${encodeURIComponent(item.id)}`, 'DELETE', { expectedVersion: item.version });
    }
    return;
  }
  if ('shoppingMode' in control.dataset) shoppingMode = !shoppingMode;
  editingShoppingItem = items.find(item => item.id === control.dataset.shoppingEdit) || null;
  render();
  if (editingShoppingItem) document.querySelector('#shopping-item-form input')?.focus();
});
app.addEventListener('submit', event => {
  const form = event.target;
  if (!['shopping-list-form', 'shopping-item-form'].includes(form.id)) return;
  event.preventDefault();
  const fields = Object.fromEntries(new FormData(form));
  if (form.id === 'shopping-list-form') {
    void saveShopping('/api/shopping/lists', 'POST', fields);
  } else if (editingShoppingItem) {
    const { id, version } = editingShoppingItem;
    void saveShopping(`/api/shopping/items/${encodeURIComponent(id)}`, 'PUT', { ...fields, expectedVersion: version });
  } else {
    void saveShopping(`/api/shopping/lists/${encodeURIComponent(shoppingList)}/items`, 'POST', fields);
  }
});

async function refreshQueuedOperations() {
  const householdId = me?.householdId;
  const memberId = me?.id;
  if (!householdId || !memberId) {
    queuedOperations = [];
    queuePanelOpen = false;
    return;
  }
  try {
    const pending = await queuedFor(householdId, memberId);
    if (me?.id !== memberId || me?.householdId !== householdId) return;
    const summarize = entries => entries.map(operation =>
      [operation.key, operation.status, operation.outcome, operation.attempt, operation.nextAt].join(':')).join('|');
    const previous = summarize(queuedOperations);
    queuedOperations = pending;
    if (!pending.length) queuePanelOpen = false;
    if (previous !== summarize(pending)) render();
  } catch {
    if (me?.id === memberId && me?.householdId === householdId) queuedOperations = [];
  }
}

function queuedItemFor(operation) {
  const candidates = [...items, ...(shoppingData?.items || []), ...(dashboardData?.chores || []),
    ...(dashboardData?.overdue || []), ...(dashboardData?.unscheduled || [])];
  return candidates.find(item => item.id === operation.itemId);
}

async function cancelQueuedOperation(key) {
  const householdId = me?.householdId;
  const memberId = me?.id;
  const operation = queuedOperations.find(entry => entry.key === key && entry.userId === memberId
    && entry.householdId === householdId);
  if (!householdId || !memberId || !operation) return;
  if (queueOperationsInFlight.has(key)) {
    setNotice('This completion is already syncing and can no longer be cancelled.', true);
    return;
  }
  try {
    await removeQueued(key, householdId, memberId);
  } catch {
    setNotice('This device could not cancel the queued completion.', true);
    return;
  }
  if (me?.id !== memberId || me?.householdId !== householdId) return;
  queuedOperations = queuedOperations.filter(entry => entry.key !== key);
  if (!queuedOperations.length) queuePanelOpen = false;
  const item = queuedItemFor(operation);
  if (item && item.version === operation.expectedVersion && item.completed) item.completed = 0;
  setNotice('Queued completion cancelled.');
  if (navigator.onLine) void loadData();
}

app.addEventListener('click', event => {
  if (event.target.closest('[data-queue-review]')) {
    queuePanelOpen = !queuePanelOpen;
    render();
    return;
  }
  const cancel = event.target.closest('[data-queue-cancel]');
  if (cancel) {
    void cancelQueuedOperation(cancel.dataset.queueCancel);
    return;
  }
  if (event.target.closest('[data-settings-retry]')) {
    settingsLoading = true;
    settingsLoadFailed = false;
    render();
    void loadData();
  }
});

function flushQueue() {
  if (!me || !navigator.onLine) return queueReplay;
  const scope = JSON.stringify([me.householdId, me.id]);
  if (queueReplay) {
    if (queueReplayScope === scope) queueReplayRequested = true;
    else queueReplayNextScope = scope;
    return queueReplay;
  }
  const householdId = me.householdId;
  const memberId = me.id;
  queueReplayScope = scope;
  queueReplayRequested = false;
  queueReplay = (async () => {
    do {
      queueReplayRequested = false;
      await replayCompletions(householdId, memberId);
    } while (queueReplayRequested && navigator.onLine
      && me?.id === memberId && me?.householdId === householdId);
  })().catch(() => {}).finally(() => {
    const replayAgain = queueReplayRequested;
    const replayNextScope = queueReplayNextScope;
    queueReplayRequested = false;
    queueReplayNextScope = null;
    queueReplay = null;
    queueReplayScope = null;
    const currentScope = me ? JSON.stringify([me.householdId, me.id]) : null;
    if (navigator.onLine && currentScope
        && (replayNextScope === currentScope || scope !== currentScope
          || (replayAgain && scope === currentScope))) {
      void flushQueue();
    }
  });
  return queueReplay;
}

function scheduleQueueReplay(delay) {
  const retryAt = Date.now() + Math.max(100, Math.min(delay, 60_000));
  if (queueRetryTimer && queueRetryAt <= retryAt) return;
  if (queueRetryTimer) clearTimeout(queueRetryTimer);
  queueRetryAt = retryAt;
  queueRetryTimer = setTimeout(() => {
    queueRetryTimer = null;
    queueRetryAt = 0;
    void flushQueue();
  }, retryAt - Date.now());
}

async function setQueuedState(operation, status, outcome = '', nextAt = 0, attempt = operation.attempt) {
  const updated = { ...operation, status, outcome, nextAt, attempt };
  await storeQueued(updated);
  Object.assign(operation, updated);
  return operation;
}

function conflictOutcome(status) {
  return ({ 403: 'forbidden', 404: 'missing', 409: 'stale', 422: 'invalid' })[status] || 'rejected';
}

async function scheduleQueueRetry(operation) {
  const attempt = operation.attempt + 1;
  if (attempt >= 3) {
    await setQueuedState(operation, 'failed', 'retry-limit', 0, attempt);
    return;
  }
  const delay = 1000 * (2 ** (attempt + 1));
  await setQueuedState(operation, 'retrying', '', Date.now() + delay, attempt);
  scheduleQueueReplay(delay);
}

async function replayCompletions(householdId, memberId) {
  if (!householdId || !memberId || me?.id !== memberId || me?.householdId !== householdId) return;
  const operations = await queuedFor(householdId, memberId);
  if (!operations.length || me?.id !== memberId || me?.householdId !== householdId) return;
  const now = Date.now();
  const eligible = operations.filter(operation => !['conflict', 'failed', 'syncing'].includes(operation.status));
  const queue = eligible.filter(operation => operation.nextAt <= now);
  if (!queue.length) {
    const nextAt = Math.min(...eligible.map(operation => operation.nextAt).filter(value => value > now));
    if (Number.isFinite(nextAt)) scheduleQueueReplay(nextAt - now);
    await refreshQueuedOperations();
    return;
  }
  let session;
  try {
    const response = await api('/api/me');
    if (response.status === 401) {
      await Promise.all(queue.map(operation => setQueuedState(operation, 'reauth')));
      await expireLocalSession();
      return;
    }
    if (!response.ok) {
      await Promise.all(queue.map(operation => scheduleQueueRetry(operation)));
      await refreshQueuedOperations();
      return;
    }
    session = await response.json();
  } catch {
    await Promise.all(queue.map(operation => scheduleQueueRetry(operation).catch(() => {})));
    await refreshQueuedOperations();
    return;
  }
  if (me?.id !== memberId || me?.householdId !== householdId) return;
  if (session.user?.id !== memberId || session.user?.householdId !== householdId) {
    await Promise.all(queue.map(operation => setQueuedState(operation, 'reauth')));
    await expireLocalSession();
    return;
  }
  csrf = session.csrf;
  let refreshed = false;
  let refreshData = false;
  for (const operation of queue) {
    if (me?.id !== memberId || me?.householdId !== householdId) return;
    if (queueOperationsInFlight.has(operation.key)) continue;
    queueOperationsInFlight.add(operation.key);
    try {
      await setQueuedState(operation, 'syncing');
      render();
      const response = await api(`/api/items/${encodeURIComponent(operation.itemId)}/complete`, {
        method: 'POST',
        body: JSON.stringify({ csrf: session.csrf, memberId, expectedVersion: operation.expectedVersion,
          mutationId: operation.operationId }),
      });
      if (me?.id !== memberId || me?.householdId !== householdId) {
        await setQueuedState(operation, 'pending').catch(() => {});
        return;
      }
      if (response.status === 401) {
        await setQueuedState(operation, 'reauth');
        await expireLocalSession();
        return;
      }
      if (response.status >= 500 || response.status === 408 || response.status === 429) {
        await scheduleQueueRetry(operation);
      } else if (!response.ok) {
        await setQueuedState(operation, 'conflict', conflictOutcome(response.status));
        refreshData = true;
      } else {
        await removeQueued(operation.key, householdId, memberId);
        refreshed = true;
      }
    } catch {
      await scheduleQueueRetry(operation).catch(() => {});
    } finally {
      queueOperationsInFlight.delete(operation.key);
      if (me?.id === memberId && me?.householdId === householdId) render();
    }
  }
  if ((refreshed || refreshData) && me?.id === memberId && me?.householdId === householdId) await loadData();
  else if (me?.id === memberId && me?.householdId === householdId) await refreshQueuedOperations();
}
async function complete(id) {
  const sources = screen === 'shopping' ? (shoppingData?.items || []) : screen === 'today'
    ? [...(dashboardData?.chores || []), ...(dashboardData?.overdue || []), ...(dashboardData?.unscheduled || [])]
    : items;
  const item = sources.find(entry => entry.id === id);
  if (!item || !me?.householdId || !me?.id || me.role === 'display') return;
  const householdId = me.householdId;
  const memberId = me.id;
  const original = item.completed;
  const operationId = crypto.randomUUID();
  const operation = { key: `${householdId}:${memberId}:${operationId}`, householdId, userId: memberId,
    itemId: item.id, expectedVersion: item.version, operationId, attempt: 0, nextAt: 0,
    status: 'pending', outcome: '' };
  item.completed = 1;
  render();
  let response;
  try {
    response = await api(`/api/items/${encodeURIComponent(id)}/complete`, { method: 'POST',
      body: JSON.stringify({ csrf, expectedVersion: operation.expectedVersion, mutationId: operation.operationId,
        memberId: operation.userId }) });
  } catch {
    const disconnected = !navigator.onLine;
    operation.attempt = disconnected ? 0 : 1;
    operation.status = disconnected ? 'pending' : 'retrying';
    operation.nextAt = disconnected ? 0 : Date.now() + 2000;
    try {
      await storeQueued(operation);
    } catch {
      item.completed = original;
      setNotice('This device could not queue the change. Reconnect and try again.', true);
      return;
    }
    if (me?.id === memberId && me?.householdId === householdId) {
      await refreshQueuedOperations();
      offline = true;
      authState = 'offline-authorized';
      if (!disconnected) scheduleQueueReplay(2000);
      setNotice('Completion is queued for this signed-in member. It will sync after reconnection.');
    }
    return;
  }
  if (response.status === 401) {
    item.completed = original;
    await expireLocalSession();
    return;
  }
  if (response.status === 403) {
    item.completed = original;
    setNotice('This account is not allowed to complete that task.', true);
    return;
  }
  if (response.status === 404) {
    items = items.filter(entry => entry.id !== id);
    setNotice('That task no longer exists. The list has been refreshed.');
    render();
    return;
  }
  if (response.status === 409) {
    item.completed = original;
    setNotice('This task changed on another device. Refreshing the household list.');
    await loadData();
    return;
  }
  if (response.status === 422) {
    item.completed = original;
    const data = await response.json();
    setNotice(data.error || 'Refresh this task before completing it.', true);
    render();
    return;
  }
  if (response.status >= 500 || response.status === 408 || response.status === 429) {
    operation.attempt = 1;
    operation.status = 'retrying';
    operation.nextAt = Date.now() + 2000;
    try {
      await storeQueued(operation);
      await refreshQueuedOperations();
    } catch {
      item.completed = original;
      setNotice('This device could not queue a retry. Please try again.', true);
      return;
    }
    scheduleQueueReplay(2000);
    setNotice('The server is temporarily unavailable. This completion will retry.');
    return;
  }
  if (!response.ok) {
    item.completed = original;
    setNotice('The task could not be completed.', true);
    return;
  }
  const saved = await response.json();
  Object.assign(item, saved);
  offline = false;
  authState = 'authenticated';
  render();
}
const itemRequests = new WeakMap();

async function submitItem(form) {
  const fields = new FormData(form);
  const kind = screen.slice(4);
  const payload = {
    kind, title: fields.get('title'), details: fields.get('details'), dueAt: fields.get('dueAt'),
    assignedTo: fields.get('assignedTo'), points: Number(fields.get('points') || 0),
  };
  const fingerprint = JSON.stringify(payload);
  let mutation = itemRequests.get(form);
  if (!mutation || mutation.fingerprint !== fingerprint) {
    mutation = { fingerprint, id: crypto.randomUUID() };
    itemRequests.set(form, mutation);
  }
  const previous = screen;
  const actor = me?.id;
  try {
    const response = await api('/api/items', { method: 'POST', body: JSON.stringify({ ...payload, csrf, mutationId: mutation.id }) });
    if (previous !== screen || actor !== me?.id) return;
    if (response.status === 401) return expireLocalSession();
    const result = await response.json();
    if (!response.ok) throw Error(result.error);
    screen = kind === 'task' ? 'tasks' : 'more';
    message = 'Saved to your household.';
    error = '';
    await loadData();
  } catch (err) {
    if (previous === screen && actor === me?.id) showFormError(err instanceof TypeError ? 'Reconnect to save this record.' : err.message);
  }
}
app.addEventListener('click',async e=>{const nav=e.target.closest('[data-nav]'),act=e.target.closest('[data-action]'),check=e.target.closest('[data-complete]'),newKind=e.target.closest('[data-new-kind]');if(nav){if(screen==='inventory-form')stopInventoryScanner();if(screen==='wall'){clearInterval(wallSlideshowTimer);wallSlideshowTimer=null;if(document.fullscreenElement)void document.exitFullscreen?.().catch(()=>{})}quickOpen=false;screen=nav.dataset.nav;settingsLoading=screen==='settings';settingsLoadFailed=false;message='';error='';if(screen==='more'||screen==='settings')render();await loadData();return}if(newKind?.dataset.newKind==='meal'){void openMeal();return}if(['chore','reward','recipe','inventory','announcement'].includes(newKind?.dataset.newKind)){openDomainForm(newKind.dataset.newKind);return}if(newKind?.dataset.newKind==='event'){quickOpen=false;openCalendarForm();return}if(newKind?.dataset.newKind==='shopping'){quickOpen=false;screen='shopping';await loadData();return}if(newKind){quickOpen=false;screen=`new:${newKind.dataset.newKind}`;message='';render();return}if(check){await complete(check.dataset.complete);return}if(act?.dataset.action==='add'){quickOpen=!quickOpen;render();return}if(act?.dataset.action==='logout'){const leavingId=me.id,leavingHousehold=me.householdId;localStorage.setItem(SIGNED_OUT,'1');try{await api('/api/logout',{method:'POST',body:JSON.stringify({csrf})})}catch{}if(live){live.close();live=null}try{await clearQueued(leavingHousehold,leavingId)}catch{}try{await clearTrustedSnapshot()}catch{}clearLegacyCaches();resetPrivateViews();clearOfflineSnapshotMemory();me=null;csrf='';members=[];items=[];offline=false;authState='signed-out';screen='today';render();return}if(act?.dataset.action==='theme'){const cur=document.documentElement.dataset.theme||'system',next=cur==='system'?'light':cur==='light'?'dark':'system';applyTheme(next);return}});

app.addEventListener('click', event => {
  const action = event.target.closest('button')?.dataset;
  if (!action || !me) return;
  if (screen === 'maintenance' && action.maintenanceHistoryMore) {
    void searchPropertyCareHistory('maintenance', maintenanceHistorySearch?.filters || {}, action.maintenanceHistoryMore, true);
    return;
  }
  if (screen === 'vehicles' && action.vehicleHistoryMore) {
    void searchPropertyCareHistory('vehicles', vehicleHistorySearch?.filters || {}, action.vehicleHistoryMore, true);
    return;
  }
  if (screen === 'inventory' && action.inventoryHistoryMore) {
    void searchInventoryHistory(inventoryHistorySearch?.filters || {}, action.inventoryHistoryMore, true);
    return;
  }
  if (action.restoreToday !== undefined) {
    const form = document.querySelector('#today-preferences-form');
    if (form) {
      for (const checkbox of form.querySelectorAll('[name="visibleSections"]')) checkbox.checked = true;
      const list = form.querySelector('.today-section-order');
      if (list) {
        const rows = new Map([...list.querySelectorAll('[data-today-order]')]
          .map(row => [row.dataset.todayOrder, row]));
        for (const id of TODAY_SECTIONS) if (rows.has(id)) list.append(rows.get(id));
        updateTodayOrderButtons(list);
      }
      form.requestSubmit();
    }
    return;
  }
  if (action.todayMove) {
    const row = event.target.closest('[data-today-order]');
    const neighbor = action.todayMove === 'up' ? row?.previousElementSibling : row?.nextElementSibling;
    if (row && neighbor) {
      if (action.todayMove === 'up') neighbor.before(row);
      else neighbor.after(row);
      updateTodayOrderButtons(row.parentElement);
    }
    return;
  }
  if (action.propertyOpen === 'maintenance') return openDomainForm('maintenance');
  if (action.propertyOpen === 'vehicle') return openDomainForm('vehicle');
  if (action.maintTemplate) return openDomainForm('maintenance', { templateTitle: action.maintTemplate });
  if (screen === 'maintenance' || screen === 'maintenance-form' || screen === 'maintenance-complete-form') {
    if (action.maintEdit) {
      const item = propertyCareData?.schedules.find(row => row.id === action.maintEdit);
      if (item) openDomainForm('maintenance', item);
    }
    if (action.maintComplete) {
      const item = propertyCareData?.schedules.find(row => row.id === action.maintComplete);
      if (item) openDomainForm('maintenance-complete', item);
    }
    if (action.maintArchive) {
      const item = propertyCareData?.schedules.find(row => row.id === action.maintArchive);
      if (item && window.confirm(`Archive ${item.title}? Its completion history will be kept.`))
        void saveDomain(`/api/maintenance/${encodeURIComponent(item.id)}`, 'DELETE', { expectedVersion: item.version }, 'Maintenance schedule archived.', 'maintenance');
    }
  }
  if (screen === 'vehicles' || screen === 'vehicle-form' || screen === 'vehicle-service-form') {
    if (action.vehicleEdit) {
      const item = propertyCareData?.vehicles.find(row => row.id === action.vehicleEdit);
      if (item) openDomainForm('vehicle', item);
    }
    if (action.serviceNew) {
      const vehicle = propertyCareData?.vehicles.find(row => row.id === action.serviceNew);
      if (vehicle) openDomainForm('vehicle-service', { vehicle, serviceKind: action.serviceKind || '' });
    }
  }
});
app.addEventListener('submit',async e=>{const form=e.target;if(form.id==='item-form'){e.preventDefault();await submitItem(form);return}if(form.id==='member-form'){e.preventDefault();try{const payload=Object.fromEntries(new FormData(form));payload.csrf=csrf;const r=await api('/api/members',{method:'POST',body:JSON.stringify(payload)}),d=await r.json();if(!r.ok)throw Error(d.error);form.reset();message='Member added.';await loadData()}catch(err){error=err.message;render()}return}if(form.dataset.profileId){e.preventDefault();document.activeElement?.blur();try{const payload={...Object.fromEntries(new FormData(form)),targetId:form.dataset.profileId,csrf};const r=await api('/api/members/profile',{method:'PUT',body:JSON.stringify(payload)}),d=await r.json();if(!r.ok)throw Error(d.error);if(d.id===me.id)Object.assign(me,{displayName:d.displayName,color:d.color,avatar:d.avatar});markFormClean(form);message='Profile saved.';await loadData()}catch(err){error=err.message;render()}return}if(form.dataset.memberReset){e.preventDefault();document.activeElement?.blur();try{const payload={...Object.fromEntries(new FormData(form)),targetId:form.dataset.memberReset,csrf};const r=await api('/api/members/password/reset',{method:'POST',body:JSON.stringify(payload)}),d=await r.json();if(!r.ok)throw Error(d.error);form.reset();message='Password reset. Active sessions were revoked.';await loadData()}catch(err){error=err.message;render()}return}if(form.id==='password-form'){e.preventDefault();document.activeElement?.blur();try{const payload=Object.fromEntries(new FormData(form));payload.csrf=csrf;const r=await api('/api/password',{method:'POST',body:JSON.stringify(payload)}),d=await r.json();if(!r.ok)throw Error(d.error);form.reset();message='Password updated. Other sessions were signed out.';await loadData()}catch(err){error=err.message;render()}}});

app.addEventListener('submit', async event => {
  const form = event.target;
  if (form.id === 'reminder-edit-form') {
    event.preventDefault();
    document.activeElement?.blur();
    const source = new FormData(form);
    const payload = Object.fromEntries(source);
    payload.expectedVersion = Number(form.dataset.version);
    payload.dueAt = reminderDueAt(payload.dueAt, form.dataset.initialDueLocal, form.dataset.originalDueAt);
    payload.interval = Number(payload.interval);
    payload.memberIds = ['owner', 'admin', 'adult'].includes(me.role) ? source.getAll('memberIds') : [me.id];
    payload.csrf = csrf;
    payload.mutationId = crypto.randomUUID();
    try {
      const response = await api(`/api/reminders/${encodeURIComponent(form.dataset.reminderId)}`,
        { method: 'PUT', body: JSON.stringify(payload) });
      const data = await response.json();
      if (!response.ok) throw Error(data.error || 'The reminder could not be updated.');
      reminderEditingId = null;
      markFormClean(form);
      message = 'Reminder updated.';
      error = '';
      await loadData();
    } catch (err) { error = err.message; render(); }
    return;
  }
  if (form.id === 'reminder-form') {
    event.preventDefault();
    document.activeElement?.blur();
    const source = new FormData(form);
    const payload = Object.fromEntries(source);
    payload.dueAt = new Date(payload.dueAt).toISOString();
    payload.interval = Number(payload.interval);
    payload.memberIds = ['owner', 'admin', 'adult'].includes(me.role) ? source.getAll('memberIds') : [me.id];
    payload.csrf = csrf;
    payload.mutationId = crypto.randomUUID();
    try {
      const response = await api('/api/reminders', { method: 'POST', body: JSON.stringify(payload) });
      const data = await response.json();
      if (!response.ok) throw Error(data.error || 'The reminder could not be saved.');
      message = 'Reminder saved.';
      error = '';
      await loadData();
    } catch (err) { error = err.message; render(); }
    return;
  }
  if (form.id === 'notification-preferences-form') {
    event.preventDefault();
    const source = new FormData(form);
    const payload = { enabled: source.has('enabled'), quietStart: source.get('quietStart') || null,
      quietEnd: source.get('quietEnd') || null, timezone: source.get('timezone'), csrf };
    try {
      const response = await api('/api/notifications/preferences', { method: 'PUT', body: JSON.stringify(payload) });
      const data = await response.json();
      if (!response.ok) throw Error(data.error || 'Notification preferences could not be saved.');
      message = 'Notification preferences saved.';
      error = '';
      await loadData();
    } catch (err) { error = err.message; render(); }
  }
});

app.addEventListener('click', async event => {
  const read = event.target.closest('[data-notification-read]');
  const cancel = event.target.closest('[data-reminder-cancel]');
  const edit = event.target.closest('[data-reminder-edit]');
  const cancelEdit = event.target.closest('[data-reminder-edit-cancel]');
  if (edit) {
    reminderEditingId = edit.dataset.reminderEdit;
    error = '';
    render();
  } else if (cancelEdit) {
    reminderEditingId = null;
    error = '';
    render();
  } else if (read) {
    try {
      const response = await api(`/api/notifications/${encodeURIComponent(read.dataset.notificationRead)}/read`,
        { method: 'POST', body: JSON.stringify({ csrf }) });
      const data = await response.json();
      if (!response.ok) throw Error(data.error || 'The notification could not be updated.');
      await loadData();
    } catch (err) { error = err.message; render(); }
  } else if (cancel) {
    const mutationId = crypto.randomUUID();
    try {
      const response = await api(`/api/reminders/${encodeURIComponent(cancel.dataset.reminderCancel)}`,
        { method: 'DELETE', body: JSON.stringify({ csrf, expectedVersion: Number(cancel.dataset.version), mutationId }) });
      const data = await response.json();
      if (!response.ok) throw Error(data.error || 'The reminder could not be cancelled.');
      message = 'Reminder cancelled.';
      error = '';
      await loadData();
    } catch (err) { error = err.message; render(); }
  }
});
app.addEventListener('click',async e=>{const status=e.target.closest('[data-account-status]'),revoke=e.target.closest('[data-session-revoke]');if(status){const disabled=status.dataset.active==='true';if(disabled&&!window.confirm('Disable this account and sign out its active devices?'))return;try{const r=await api('/api/members/status',{method:'POST',body:JSON.stringify({csrf,targetId:status.dataset.accountStatus,disabled})}),d=await r.json();if(!r.ok)throw Error(d.error);message=disabled?'Account disabled.':'Account reactivated.';await loadData()}catch(err){error=err.message;render()}return}if(revoke){if(!window.confirm('Revoke this device session?'))return;try{const r=await api('/api/sessions/revoke',{method:'POST',body:JSON.stringify({csrf,deviceId:revoke.dataset.sessionRevoke})}),d=await r.json();if(!r.ok)throw Error(d.error);if(d.current){await expireLocalSession();return}message='Device session revoked.';await loadData()}catch(err){error=err.message;render()}}});
app.addEventListener('click', async event => {
  const control = event.target.closest('[data-member-sessions]');
  if (!control) return;
  try {
    const response = await api('/api/sessions/list', { method: 'POST',
      body: JSON.stringify({ csrf, targetId: control.dataset.memberSessions }) });
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Sessions could not be loaded.');
    memberSessionsData = { ...memberSessionsData, [control.dataset.memberSessions]: data.sessions };
    render();
  } catch (err) {
    error = err.message || 'Sessions could not be loaded.';
    render();
  }
});

app.addEventListener('submit', async event => {
  const form = event.target;
  if (!['invitation-form', 'managed-child-form', 'parent-pin-form'].includes(form.id)
      && !form.dataset.switchProfile) return;
  event.preventDefault();
  const fields = Object.fromEntries(new FormData(form));
  try {
    let path;
    let method = 'POST';
    let body;
    if (form.id === 'invitation-form') {
      path = '/api/invitations';
      body = { ...fields, csrf };
    } else if (form.id === 'managed-child-form') {
      path = '/api/members/managed-child';
      body = { ...fields, csrf };
    } else if (form.id === 'parent-pin-form') {
      path = '/api/parent-pin';
      method = 'PUT';
      body = { ...fields, csrf };
    } else {
      path = '/api/profiles/switch';
      body = { csrf, pin: fields.pin };
      if (form.dataset.switchProfile === 'return') body.returnToParent = true;
      else body.targetId = form.dataset.switchProfile;
    }
    const response = await api(path, { method, body: JSON.stringify(body) });
    const data = response.status === 204 ? null : await response.json();
    if (!response.ok) throw Error(data?.error || 'The account change could not be saved.');
    if (path === '/api/profiles/switch') {
      const previousName = me.displayName;
      try { await clearTrustedSnapshot(); } catch {}
      trustedOfflineInfo = null;
      if (live) { live.close(); live = null; }
      resetPrivateViews();
      members = [];
      items = [];
      me = data.user;
      csrf = data.csrf;
      authState = 'authenticated';
      offline = false;
      screen = 'today';
      message = `Switched to ${esc(me.displayName)}.`;
      if (previousName === me.displayName) message = 'Returned to the adult profile.';
      await loadData();
      startLive();
      return;
    }
    if (form.id === 'invitation-form') { invitationCode = data.code; form.reset(); }
    if (form.id === 'managed-child-form') form.reset();
    if (form.id === 'parent-pin-form') { parentPinConfigured = true; form.reset(); }
    document.activeElement?.blur();
    message = form.id === 'invitation-form' ? 'Invitation created. Share the code once.'
      : form.id === 'managed-child-form' ? 'Managed child profile created.' : 'Parent PIN updated.';
    error = '';
    await loadData();
  } catch (err) {
    error = err.message || 'The account change could not be saved.';
    render();
  }
});

app.addEventListener('click', async event => {
  const revoke = event.target.closest('[data-invitation-revoke]');
  const copy = event.target.closest('[data-copy-invitation]');
  if (revoke) {
    if (!window.confirm('Revoke this one-time household invitation?')) return;
    try {
      const response = await api(`/api/invitations/${encodeURIComponent(revoke.dataset.invitationRevoke)}`, {
        method: 'DELETE', body: JSON.stringify({ csrf }),
      });
      const data = await response.json();
      if (!response.ok) throw Error(data.error || 'Invitation could not be revoked.');
      message = 'Invitation revoked.';
      await loadData();
    } catch (err) { error = err.message || 'Invitation could not be revoked.'; render(); }
  } else if (copy) {
    try {
      await navigator.clipboard.writeText(invitationCode);
      message = 'Invitation code copied.';
      render();
    } catch {
      error = 'Copy is unavailable here. Select the code and copy it manually.';
      render();
    }
  }
});
app.addEventListener('click', event => {
  const action = event.target.closest('button')?.dataset;
  if (!action || screen !== 'budget') return;
  if ('budgetArchiveMore' in action) {
    void loadMoreBudgetArchives();
    return;
  }
  if ('budgetArchiveClear' in action) {
    budgetArchiveSearch = null;
    error = '';
    void loadData();
    return;
  }
  const bill = budgetData?.bills.find(record => record.id === (action.budgetBillPay || action.budgetBillArchive));
  if (action.budgetBillPay && bill) {
    const amount = `${Math.trunc(bill.amountCents / 100)}.${String(bill.amountCents % 100).padStart(2, '0')}`;
    void saveDomain(`/api/budget/bills/${encodeURIComponent(bill.id)}/pay`, 'POST',
      { expectedVersion: bill.version, paidOn: householdDate(me.timezone), amount }, 'Bill payment recorded.');
  }
  if (action.budgetBillArchive && bill && window.confirm(`Archive ${bill.title}?`)) {
    void saveDomain(`/api/budget/bills/${encodeURIComponent(bill.id)}`, 'DELETE',
      { expectedVersion: bill.version }, 'Bill archived.');
  }
  const income = budgetData?.income.find(record => record.id === action.budgetIncomeArchive);
  if (income && window.confirm(`Archive ${income.source} income for ${income.month}?`)) {
    void saveDomain(`/api/budget/income/${encodeURIComponent(income.id)}`, 'DELETE',
      { expectedVersion: income.version }, 'Income record archived.');
  }
  const expense = budgetData?.expenses.find(record => record.id === action.budgetExpenseArchive);
  if (expense && window.confirm(`Archive ${expense.description}?`)) {
    void saveDomain(`/api/budget/expenses/${encodeURIComponent(expense.id)}`, 'DELETE',
      { expectedVersion: expense.version }, 'Expense record archived.');
  }
  const archiveEntries = budgetData?.archiveSearch?.result?.entries || [];
  const archivedIncome = [...(budgetData?.archivedIncome || []), ...archiveEntries]
    .find(record => record.kind !== 'expense' && record.id === action.budgetIncomeRestore);
  if (archivedIncome) {
    void saveDomain(`/api/budget/income/${encodeURIComponent(archivedIncome.id)}/restore`, 'POST',
      { expectedVersion: archivedIncome.version }, 'Income record restored.');
  }
  const archivedExpense = [...(budgetData?.archivedExpenses || []), ...archiveEntries]
    .find(record => record.kind !== 'income' && record.id === action.budgetExpenseRestore);
  if (archivedExpense) {
    void saveDomain(`/api/budget/expenses/${encodeURIComponent(archivedExpense.id)}/restore`, 'POST',
      { expectedVersion: archivedExpense.version }, 'Expense record restored.');
  }
  const target = budgetData?.targets.find(record => record.id === action.budgetTargetArchive);
  if (target && window.confirm(`Archive the ${target.category} target for ${target.month}?`)) {
    void saveDomain(`/api/budget/targets/${encodeURIComponent(target.id)}`, 'DELETE',
      { expectedVersion: target.version }, 'Monthly target archived.');
  }
  const goal = budgetData?.goals.find(record => record.id === action.budgetGoalArchive);
  if (goal && window.confirm(`Archive ${goal.title}?`)) {
    void saveDomain(`/api/budget/goals/${encodeURIComponent(goal.id)}`, 'DELETE',
      { expectedVersion: goal.version }, 'Savings goal archived.');
  }
});
app.addEventListener('click', event => {
  if (screen !== 'devotional') return;
  const button = event.target.closest('button')?.dataset;
  if (!button) return;
  if (button.readingProgress) {
    const completed = button.completed !== 'true';
    const fields = { planId: button.readingProgress, dayNumber: Number(button.day), completed };
    if (Number(button.version) > 0) fields.expectedVersion = Number(button.version);
    void saveDomain('/api/devotional/progress', 'POST', fields, completed ? 'Reading marked complete.' : 'Reading progress updated.');
  } else if (button.devotionalArchive && window.confirm('Archive this reading?')) {
    void saveDomain(`/api/devotional/${encodeURIComponent(button.devotionalArchive)}`, 'DELETE',
      { expectedVersion: Number(button.version) }, 'Reading archived.');
  } else if (button.planArchive && window.confirm('Archive this reading plan?')) {
    void saveDomain(`/api/devotional/plans/${encodeURIComponent(button.planArchive)}`, 'DELETE',
      { expectedVersion: Number(button.version) }, 'Reading plan archived.');
  } else if (button.prayerArchive && window.confirm('Archive this prayer request?')) {
    void saveDomain(`/api/devotional/prayers/${encodeURIComponent(button.prayerArchive)}`, 'DELETE',
      { expectedVersion: Number(button.version) }, 'Prayer request archived.');
  }
});
app.addEventListener('click', event => {
  if (screen !== 'emergency') return;
  const button = event.target.closest('button[data-emergency-archive]');
  if (!button || !window.confirm('Archive this emergency record?')) return;
  void saveDomain(`/api/emergency/${encodeURIComponent(button.dataset.emergencyArchive)}`, 'DELETE',
    { expectedVersion: Number(button.dataset.version) }, 'Emergency record archived.');
});
app.addEventListener('submit', event => {
  const form = event.target;
  if (!form.matches('.emergency-form')) return;
  event.preventDefault();
  document.activeElement?.blur();
  const fields = Object.fromEntries(new FormData(form));
  if (fields.expectedVersion) fields.expectedVersion = Number(fields.expectedVersion);
  if (form.id === 'emergency-create') {
    void saveDomain('/api/emergency', 'POST', fields, 'Emergency information saved.');
  } else if (form.matches('[data-emergency-edit]')) {
    void saveDomain(`/api/emergency/${encodeURIComponent(form.dataset.emergencyEdit)}`, 'PUT', fields, 'Emergency information updated.');
  }
});
app.addEventListener('click', event => {
  if (screen !== 'documents') return;
  const button = event.target.closest('button[data-document-archive]');
  if (!button || !window.confirm('Archive this document?')) return;
  void saveDomain(`/api/documents/${encodeURIComponent(button.dataset.documentArchive)}`, 'DELETE',
    { expectedVersion: Number(button.dataset.version) }, 'Document archived.');
});
app.addEventListener('submit', async event => {
  const form = event.target;
  if (form.id === 'document-search') {
    event.preventDefault();
    const fields = new FormData(form);
    documentQuery = String(fields.get('q') || '').trim();
    documentCategory = String(fields.get('category') || '');
    await loadData();
    return;
  }
  if (!form.matches('.document-form')) return;
  event.preventDefault();
  document.activeElement?.blur();
  const fields = Object.fromEntries(new FormData(form));
  if (fields.expectedVersion) fields.expectedVersion = Number(fields.expectedVersion);
  if (form.matches('[data-document-edit]')) {
    void saveDomain(`/api/documents/${encodeURIComponent(form.dataset.documentEdit)}`, 'PUT', fields, 'Document metadata updated.');
    return;
  }
  if (form.id !== 'document-upload' || domainSaving) return;
  const file = form.querySelector('input[type=file]')?.files?.[0];
  if (!file) return showFormError('Choose a PDF or image file.');
  if (file.size < 1 || file.size > 10 * 1024 * 1024) return showFormError('Choose a file up to 10 MB.');
  if (!['application/pdf','image/png','image/jpeg','image/webp'].includes(file.type)) return showFormError('Choose a PDF, PNG, JPEG or WebP file.');
  if (fields.category === 'medical') fields.accessScope = 'adults';
  const fingerprint = JSON.stringify([file.name,file.size,file.lastModified,file.type,fields.title,fields.description,fields.category,fields.accessScope,fields.attachment]);
  let pending = documentUploadRequests.get(form);
  if (!pending || pending.fingerprint !== fingerprint) {
    pending = { fingerprint, mutationId: crypto.randomUUID() };
    documentUploadRequests.set(form, pending);
  }
  const attachment = String(fields.attachment || '').split('|');
  const metadata = { title: fields.title, description: fields.description || '', category: fields.category,
    accessScope: fields.accessScope, originalName: file.name, contentType: file.type };
  if (attachment.length === 2 && attachment[0] && attachment[1]) {
    metadata.targetType = attachment[0];
    metadata.targetId = attachment[1];
  }
  const body = new Blob([JSON.stringify(metadata), '\n', file], { type: 'application/octet-stream' });
  domainSaving = true;
  const userId = me?.id;
  try {
    const response = await fetch('/api/documents', { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/octet-stream', 'X-CSRF-Token': csrf, 'X-Mutation-Id': pending.mutationId }, body });
    if (me?.id !== userId || screen !== 'documents') return;
    if (response.status === 401) return expireLocalSession();
    const result = await response.json();
    if (!response.ok) throw Error(result.error || 'The document could not be uploaded.');
    documentUploadRequests.delete(form);
    message = 'Document uploaded.';
    error = '';
    await loadData();
  } catch (err) {
    if (me?.id === userId && screen === 'documents') showFormError(err instanceof TypeError ? 'Reconnect to upload this document.' : err.message);
  } finally {
    domainSaving = false;
  }
});
app.addEventListener('submit', event => {
  const form = event.target;
  if (!form.matches('.devotional-form')) return;
  event.preventDefault();
  document.activeElement?.blur();
  const fields = Object.fromEntries(new FormData(form));
  if (fields.expectedVersion) fields.expectedVersion = Number(fields.expectedVersion);
  if (form.id === 'devotional-create') {
    void saveDomain('/api/devotional', 'POST', fields, 'Reading saved.');
  } else if (form.id === 'reading-plan-create') {
    void saveDomain('/api/devotional/plans', 'POST', {
      title: fields.title, startOn: fields.startOn, visibility: fields.visibility,
      reminderTime: fields.reminderTime || null,
      days: [1, 2].map(number => ({ scriptureReference: fields[`reference${number}`], content: fields[`content${number}`] })),
    }, 'Reading plan saved.');
  } else if (form.matches('.devotional-reminder-form')) {
    void saveDomain(`/api/devotional/plans/${encodeURIComponent(form.dataset.planReminder)}/reminder`, 'PUT',
      { expectedVersion: Number(fields.expectedVersion), reminderTime: fields.reminderTime || null }, 'Reading reminder saved.');
  } else if (form.matches('.devotional-plan-edit-form')) {
    const days = [...form.querySelectorAll('[data-plan-day]')].map(day => ({
      scriptureReference: day.querySelector('[name=scriptureReference]').value,
      content: day.querySelector('[name=content]').value,
    }));
    void saveDomain(`/api/devotional/plans/${encodeURIComponent(form.dataset.planUpdate)}`, 'PUT', {
      expectedVersion: Number(fields.expectedVersion), title: fields.title, startOn: fields.startOn,
      visibility: fields.visibility, days,
    }, 'Reading plan updated.');
  } else if (form.id === 'prayer-create') {
    void saveDomain('/api/devotional/prayers', 'POST', fields, 'Prayer request added.');
  } else if (form.matches('.devotional-note-form')) {
    const target = form.dataset.noteDay ? { planDayId: form.dataset.noteDay } : { devotionalId: form.dataset.noteDevotional };
    void saveDomain('/api/devotional/notes', 'POST', { ...fields, ...target }, 'Private note saved.');
  } else if (form.matches('.devotional-answer-form')) {
    void saveDomain(`/api/devotional/prayers/${encodeURIComponent(form.dataset.prayerAnswer)}/answer`, 'POST', fields, 'Prayer response saved.');
  }
});
app.addEventListener('change', event => {
  if (event.target.id !== 'budget-month' || !event.target.value) return;
  budgetMonth = event.target.value;
  void loadData();
});
app.addEventListener('submit', event => {
  const form = event.target;
  if (!form.matches('.budget-form')) return;
  event.preventDefault();
  document.activeElement?.blur();
  const fields = Object.fromEntries(new FormData(form));
  if (fields.expectedVersion) fields.expectedVersion = Number(fields.expectedVersion);
  if (form.id === 'budget-archive-search-form') {
    budgetArchiveSearch = { hasSearched: true, loading: true, loadingMore: false, error: '', result: null,
      filters: { query: fields.query, kind: fields.kind, startMonth: fields.startMonth, endMonth: fields.endMonth } };
    markFormClean(form);
    error = '';
    render();
    void loadData();
  } else if (form.id === 'budget-range-report-form') {
    budgetReportRange = { startMonth: fields.startMonth, endMonth: fields.endMonth };
    void loadData();
  } else if (form.id === 'budget-income-form') {
    void saveDomain('/api/budget/income', 'POST', fields, 'Income recorded.');
  } else if (form.matches('[data-budget-income-edit]')) {
    void saveDomain(`/api/budget/income/${encodeURIComponent(form.dataset.budgetIncomeEdit)}`, 'PUT', fields, 'Income updated.');
  } else if (form.id === 'budget-bill-form') {
    void saveDomain('/api/budget/bills', 'POST', fields, 'Bill saved.');
  } else if (form.matches('[data-budget-bill-edit]')) {
    void saveDomain(`/api/budget/bills/${encodeURIComponent(form.dataset.budgetBillEdit)}`, 'PUT', fields, 'Bill updated.');
  } else if (form.id === 'budget-expense-form') {
    void saveDomain('/api/budget/expenses', 'POST', fields, 'Expense recorded.');
  } else if (form.matches('[data-budget-expense-edit]')) {
    void saveDomain(`/api/budget/expenses/${encodeURIComponent(form.dataset.budgetExpenseEdit)}`, 'PUT', fields, 'Expense updated.');
  } else if (form.id === 'budget-target-form') {
    void saveDomain('/api/budget/targets', 'POST', fields, 'Monthly target saved.');
  } else if (form.matches('[data-budget-target-edit]')) {
    void saveDomain(`/api/budget/targets/${encodeURIComponent(form.dataset.budgetTargetEdit)}`, 'PUT', fields, 'Monthly target updated.');
  } else if (form.id === 'budget-goal-form') {
    void saveDomain('/api/budget/goals', 'POST', fields, 'Savings goal created.');
  } else if (form.matches('[data-budget-goal-edit]')) {
    void saveDomain(`/api/budget/goals/${encodeURIComponent(form.dataset.budgetGoalEdit)}`, 'PUT', fields, 'Savings goal updated.');
  } else if (form.matches('[data-budget-deposit]')) {
    void saveDomain(`/api/budget/goals/${encodeURIComponent(form.dataset.budgetDeposit)}/deposit`, 'POST', fields, 'Savings deposit recorded.');
  }
});
app.addEventListener('change', event => {
  if (event.target.name === 'sourceType' && event.target.closest('#calendar-subscription-form')) {
    const form = event.target.closest('#calendar-subscription-form');
    const source = event.target.value;
    const enabled = source === 'caldav';
    const providerSource = source === 'google' || source === 'microsoft';
    const urlLabel = form.querySelector('[data-subscription-url]');
    const urlInput = form.elements.url;
    if (urlLabel) urlLabel.hidden = providerSource;
    if (urlInput) {
      urlInput.required = !providerSource;
      if (providerSource) urlInput.value = '';
    }
    const credentials = form.querySelector('[data-caldav-credentials]');
    if (credentials) {
      credentials.hidden = !enabled;
      const username = credentials.querySelector('[name=username]');
      const password = credentials.querySelector('[name=appPassword]');
      if (username) username.required = enabled;
      if (password) password.required = enabled;
      if (!enabled) {
        if (username) username.value = '';
        if (password) password.value = '';
      }
    }
    const discoveryButton = form.querySelector('[data-caldav-discover]');
    const discoveryPanel = form.querySelector('[data-caldav-discovery]');
    if (discoveryButton) discoveryButton.hidden = !enabled;
    if (!enabled && discoveryPanel) {
      discoveryPanel.hidden = true;
      form.querySelector('[data-caldav-select]')?.replaceChildren();
    }
    updateProviderCalendarChoices(form, source);
  }
  if (event.target.matches('[data-caldav-select]')) {
    const form = event.target.closest('#calendar-subscription-form');
    if (form && event.target.value) form.elements.url.value = event.target.value;
  }
  if (event.target.name === 'category' && event.target.closest('.document-form') && event.target.value === 'medical') {
    const scope = event.target.closest('.document-form').querySelector('[name=accessScope]');
    if (scope) scope.value = 'adults';
  }
  if (event.target.id === 'theme-select') applyTheme(event.target.value);
});
function applyTheme(theme){document.documentElement.dataset.theme=theme;localStorage.setItem('hs-theme',theme);document.documentElement.style.colorScheme=theme==='system'?'light dark':theme}const savedTheme=localStorage.getItem('hs-theme')||'system';applyTheme(savedTheme);
let sessionCheck=null;
async function revalidateSession(){if(sessionCheck)return sessionCheck;sessionCheck=(async()=>{try{const response=await api('/api/me');if(response.status===401){await expireLocalSession();return}if(!response.ok)return;const data=await response.json();if(!data.user||data.user.id!==me?.id){await expireLocalSession();return}csrf=data.csrf;offline=false;authState='authenticated'}catch{if(me){offline=true;authState='offline-authorized'}if(!formHasDraft())render()}})();try{await sessionCheck}finally{sessionCheck=null}}
app.addEventListener('pointerdown', () => { latestInteraction = performance.now(); }, { capture: true });
app.addEventListener('keydown', () => { latestInteraction = performance.now(); }, { capture: true });

function scheduleLiveRefresh() {
  if (refreshTimer) return;
  refreshTimer = setTimeout(() => {
    refreshTimer = null;
    if (!me) return;
    if (performance.now() - latestInteraction < 350) {
      scheduleLiveRefresh();
      return;
    }
    void loadData({ background: true });
  }, 400);
}

function startLive() {
  if (!me || !navigator.onLine || !window.EventSource || live && live.readyState !== 2) return;
  live = new EventSource('/api/events');
  live.addEventListener('open', scheduleLiveRefresh);
  live.addEventListener('household-change', scheduleLiveRefresh);
  live.addEventListener('error', revalidateSession);
}

function consumeCalendarProviderNotice() {
  const url = new URL(window.location.href);
  const statuses = url.searchParams.getAll('calendarProvider');
  if (statuses.length !== 1 || !['connected', 'cancelled', 'error'].includes(statuses[0])) return;
  message = statuses[0] === 'connected' ? 'Calendar provider connected. Choose which calendars to add.'
    : statuses[0] === 'cancelled' ? 'Calendar provider connection was cancelled.'
      : 'Calendar provider connection could not be completed.';
  screen = 'calendar';
  url.searchParams.delete('calendarProvider');
  history.replaceState(history.state, '', url.pathname + url.search + url.hash);
}

window.addEventListener('storage', event => {
  if (event.key === SIGNED_OUT && event.newValue === '1' && me) void expireLocalSession();
});
window.addEventListener('online',()=>{if(offlineVaultMode){void revalidateTrustedOfflineSession();return}startLive();flushQueue()});window.addEventListener('offline',()=>{if(offlineVaultMode)return;offline=!!me;if(me)authState='offline-authorized';if(!formHasDraft())render()});
for(const eventName of ['pointerdown','keydown','touchstart'])window.addEventListener(eventName,extendOfflineLock,{passive:true});
if('serviceWorker'in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
(async()=>{try{const stateResponse=await fetch('/api/setup-state');if(!stateResponse.ok)throw Error('Household server is unavailable.');const state=await stateResponse.json();if(!state.initialized){renderAuth(true);return}if(localStorage.getItem(SIGNED_OUT)==='1'){renderAuth(false);return}const r=await api('/api/me');if(r.status===401){try{await clearTrustedSnapshot()}catch{}renderAuth(false);return}if(!r.ok)throw Error('Household server is unavailable.');const d=await r.json();if(d.user){await clearSnapshotForDifferentIdentity(d.user).catch(()=>{});me=d.user;csrf=d.csrf;authState='authenticated';consumeCalendarProviderNotice();await recoverInterruptedQueue(me.householdId,me.id).catch(()=>{});if(me.role==='display')screen='wall';await loadData();startLive()}else{authState='signed-out';renderAuth(false)}}catch(err){me=null;members=[];items=[];offline=false;authState='signed-out';if(localStorage.getItem(SIGNED_OUT)==='1'){renderAuth(false);return}if(err instanceof TypeError||!navigator.onLine){trustedOfflineInfo=await trustedSnapshotInfo().catch(()=>null);if(trustedOfflineInfo){offlineVaultMode=true;offlineUnlockError='';renderTrustedOffline();return}}error='Household server is unavailable. Connect to your local network and sign in to continue.';renderAuth(false)}})();
