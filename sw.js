/* Masar service worker: keeps the app working offline and shows reminder notifications.
   It caches only the app's own files. Diary data is never sent anywhere; it stays in IndexedDB on the phone.
   To publish an update: change VERSION below (and APP_VERSION in app.js), then upload all files. */
const VERSION = 'masar-1.0.5';
const FILES = ['./', 'index.html', 'app.js', 'config.js', 'styles.css', 'manifest.webmanifest',
  'lib/qrcode.js', 'lib/jsqr.js', 'lib/masar-link.js', 'fonts/readex-pro.woff', 'fonts/comfortaa-masar.woff',
  'icons/icon-192.png', 'icons/icon-512.png', 'icons/maskable-512.png', 'icons/apple-touch-icon.png', 'icons/favicon-32.png', 'icons/badge-96.png'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(FILES.map(f => new Request(f, { cache: 'reload' })))));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k.startsWith('masar-') && k !== VERSION).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('message', e => { if (e.data === 'skipWaiting') self.skipWaiting(); });
self.addEventListener('fetch', e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  if (req.mode === 'navigate') {
    e.respondWith(caches.match('index.html').then(r => r || fetch(req)));
    return;
  }
  /* config.js: network first, so a changed reminder address reaches phones without a new version */
  if (url.pathname.endsWith('/config.js')) {
    e.respondWith(fetch(req, { cache: 'no-store' }).then(r => { const c = r.clone(); caches.open(VERSION).then(x => x.put('config.js', c)); return r; }).catch(() => caches.match('config.js')));
    return;
  }
  e.respondWith(caches.match(req, { ignoreSearch: true }).then(r => r || fetch(req)));
});

const DB_NAME = 'masar';
/* ---- reminders: the push carries no data; the text comes from the 'notif' record on this phone ---- */
function readNotif(){
  return new Promise(res => {
    const r = indexedDB.open(DB_NAME, 1);
    r.onupgradeneeded = () => r.result.createObjectStore('kv');
    r.onerror = () => res(null);
    r.onsuccess = () => { try { const q = r.result.transaction('kv').objectStore('kv').get('notif'); q.onsuccess = () => res(q.result || null); q.onerror = () => res(null); } catch (e) { res(null); } };
  });
}
/* Since 1.0.2 the only reminder is the appointment reminder: 9 AM on each of the 3 diary days before the visit.
   The 'notif' record is { v:2, lang, visit:'YYYY-MM-DD' or '', times:[ms] }. A push arriving within 75 minutes after
   (or 10 minutes before) one of those times shows the reminder; any other push is the "Send a test" message.
   Older records (v1, with dose times) are ignored: dose alarms are no longer shown. */
function localDay(ms){ const d = new Date(ms); return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()); }
function reminderText(p, now, ar){
  const due = p && p.v === 2 && (p.times || []).some(ms => now - ms >= -10 * 60000 && now - ms <= 75 * 60000);
  if (!due) return null;
  if (p.visit && /^\d{4}-\d{2}-\d{2}$/.test(p.visit)) {
    const [y, m, d] = p.visit.split('-').map(Number), n = Math.round((Date.UTC(y, m - 1, d) - localDay(now)) / 864e5);
    if (n === 1) return ar ? 'موعد العيادة غداً. سجّل حالتك في مسار اليوم.' : 'Your clinic visit is tomorrow. Record how you feel in Masar today.';
    if (n === 2) return ar ? 'موعد العيادة بعد يومين. سجّل حالتك في مسار اليوم.' : 'Your clinic visit is in 2 days. Record how you feel in Masar today.';
    if (n >= 3) return ar ? 'موعد العيادة بعد ' + n + ' أيام. سجّل حالتك في مسار اليوم.' : 'Your clinic visit is in ' + n + ' days. Record how you feel in Masar today.';
  }
  return ar ? 'اليوم من أيام المذكرة قبل موعدك. سجّل حالتك في مسار اليوم.' : 'Today is a diary day before your visit. Record how you feel in Masar today.';
}
async function showReminder(){
  const p = await readNotif(), now = Date.now(), ar = !p || p.lang !== 'en';
  const txt = reminderText(p, now, ar);
  const body = txt || (ar ? 'هذا إشعار تجريبي من مسار. الإشعارات تعمل.' : 'This is a test notification from Masar. Notifications are working.');
  return self.registration.showNotification(ar ? 'مسار' : 'Masar', { body, tag: txt ? 'appt' : 'masar', icon: 'icons/icon-192.png', badge: 'icons/badge-96.png', lang: ar ? 'ar' : 'en', dir: ar ? 'rtl' : 'ltr', data: { url: './' } });
}
self.addEventListener('push', e => { e.waitUntil(showReminder()); });
self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
    for (const c of list) if ('focus' in c) return c.focus();
    return self.clients.openWindow('./');
  }));
});
