"""Masar upgrade test: install the live version (main), record a diary, switch the server to this
branch, tap "Update now", and check that nothing was lost.

Run from the repo root:  python3 tests/upgrade_test.py
Needs: git, Python Playwright with Chromium. The reminder server is never contacted (blocked).
"""
import functools, http.server, json, os, shutil, subprocess, sys, tempfile, threading
from playwright.sync_api import sync_playwright

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_FILES = ['index.html', 'app.js', 'config.js', 'styles.css', 'manifest.webmanifest', 'sw.js', 'lib', 'fonts', 'icons']
fails = []
import re
NEW = re.search(r"const APP_VERSION = '([\d.]+)'", open(os.path.join(REPO, 'app.js'), encoding='utf-8').read()).group(1)


def launch_args():
    # a test computer may have Chrome at /usr/bin/google-chrome instead of Playwright's own browser
    exe = os.environ.get('CHROME') or ('/usr/bin/google-chrome' if os.path.exists('/usr/bin/google-chrome') else None)
    return {'executable_path': exe, 'args': ['--no-sandbox']} if exe else {}


def check(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond:
        fails.append(what)


def wait(pg, expr, timeout=15000):
    # polls with evaluate: wait_for_function would need 'unsafe-eval', which Masar's security policy blocks
    import time
    end = time.time() + timeout / 1000
    while time.time() < end:
        try:
            if pg.evaluate('() => { try { return !!(' + expr + '); } catch (e) { return false; } }'):
                return
        except Exception:
            pass  # page navigating
        pg.wait_for_timeout(200)
    raise TimeoutError('timed out waiting for ' + expr)


def export_main(dst):
    ref = os.environ.get('MASAR_BASE', 'origin/main')
    tar = subprocess.run(['git', '-C', REPO, 'archive', ref], check=True, capture_output=True).stdout
    subprocess.run(['tar', '-x', '-C', dst], input=tar, check=True)


def copy_branch(dst):
    for f in APP_FILES:
        s = os.path.join(REPO, f)
        (shutil.copytree if os.path.isdir(s) else shutil.copy)(s, os.path.join(dst, f))


class Root:
    path = ''


class Handler(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, p):
        self.directory = Root.path
        return super().translate_path(p)

    def end_headers(self):
        self.send_header('Cache-Control', 'no-cache')
        super().end_headers()

    def log_message(self, *a):
        pass


def main():
    tmp = tempfile.mkdtemp()
    old, new = os.path.join(tmp, 'old'), os.path.join(tmp, 'new')
    os.makedirs(old); os.makedirs(new)
    export_main(old); copy_branch(new)
    Root.path = old
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%d/' % srv.server_address[1]
    errors = []
    with sync_playwright() as p:
        br = p.chromium.launch(**launch_args())
        ctx = br.new_context(viewport={'width': 390, 'height': 844})
        ctx.route('**/*workers.dev*', lambda r: r.abort())
        pg = ctx.new_page()
        pg.on('pageerror', lambda e: errors.append(str(e)))
        pg.on('console', lambda m: m.type == 'error' and 'workers.dev' not in m.text and errors.append(m.text))

        # 1. the live version: start a diary and record two states
        pg.goto(url)
        # first visit: the offline helper takes over and the page reloads once by itself
        wait(pg, "navigator.serviceWorker.controller", 15000)
        pg.wait_for_timeout(1500)
        wait(pg, "typeof APP_VERSION === 'string'")
        live = pg.evaluate('APP_VERSION')
        print('live version:', live)
        pg.click('[data-act=skipinstall]')
        pg.fill('#w_name', 'Test nickname')
        pg.click('[data-act=begin]')
        pg.click('[data-state=off]')
        pg.wait_for_timeout(300)
        pg.click('[data-state=on]')
        pg.wait_for_timeout(800)
        before = pg.evaluate("({ id: S.profile.id, n: S.events.length, name: S.profile.name, lang: S.settings.lang || '' })")
        check(before['n'] == 2, 'live app recorded 2 entries')
        pg.evaluate('navigator.serviceWorker.ready')
        pg.reload()
        wait(pg, "typeof S !== 'undefined' && S && navigator.serviceWorker.controller")
        check(pg.evaluate('S.events.length') == 2, 'live app keeps the entries after reopening')

        # 2. upload the new version, the phone sees it and the patient taps Update now
        Root.path = new
        pg.evaluate('navigator.serviceWorker.getRegistration().then(r => r.update())')
        pg.wait_for_selector('[data-act=update]', timeout=15000)
        check(True, 'update bar "A new version of Masar is ready" appears')
        with pg.expect_navigation():
            pg.click('[data-act=update]')
        wait(pg, "typeof APP_VERSION === 'string' && typeof S !== 'undefined' && S")
        check(pg.evaluate('APP_VERSION') == NEW, 'app now reports version ' + NEW)
        after = pg.evaluate("({ id: S.profile.id, n: S.events.length, name: S.profile.name, lang: S.settings.lang || '' })")
        check(after['id'] == before['id'], 'same diary ID after the update (%s)' % after['id'])
        check(after['n'] == before['n'], 'same number of entries after the update')
        check(after['name'] == before['name'], 'nickname kept on the phone')
        cache = pg.evaluate('caches.keys()')
        check(cache == ['masar-' + NEW], 'old offline copy removed, only masar-%s kept (%s)' % (NEW, cache))

        # 3. pages and files of the new version
        pg.click('[data-tab=me]')
        me = pg.inner_text('#app')
        check(NEW in me, 'Me & sharing shows version ' + NEW)
        ex = pg.evaluate('clinicExport()')
        check(ex.get('app') == 'Masar ' + NEW and ex.get('format') == 'movement-diary' and ex.get('version') == 2,
              'clinic file is movement-diary v2, tagged Masar ' + NEW)
        srcs = set(x for d in ex['days'] for x in d['source'] if x)
        check(srcs <= {'live', 'carried', 'recall'} and 'live' in srcs, 'entries recorded on the old version read as live / carried (%s)' % sorted(srcs))
        check('Test nickname' not in json.dumps(ex, ensure_ascii=False), 'clinic file carries no nickname')
        plan = pg.evaluate("(S.settings.visit = todayS().slice(0, 8) + '28', pushPlan())")
        check(all(isinstance(x, (int, float)) for x in plan['once']) and len(plan['once']) <= 3 and plan['notif']['v'] == 2,
              'appointment reminder plan: at most 3 times, notification record v2')
        for tab in ['today', 'meds', 'trends', 'me']:
            pg.evaluate("t => { ui.tab = t; render(); }", tab)
            w = pg.evaluate('document.documentElement.scrollWidth')
            check(w <= 390, 'page "%s" fits a phone width (%d px)' % (tab, w))

        # 4. a fresh install of the new version in a new browser
        ctx2 = br.new_context(viewport={'width': 390, 'height': 844})
        ctx2.route('**/*workers.dev*', lambda r: r.abort())
        p2 = ctx2.new_page()
        p2.on('pageerror', lambda e: errors.append(str(e)))
        p2.goto(url)
        wait(p2, "navigator.serviceWorker.controller", 15000)
        p2.wait_for_timeout(1500)
        p2.wait_for_selector('[data-act=skipinstall]')
        check(True, 'fresh install opens on the "Add Masar to your home screen" page')
        p2.click('[data-act=skipinstall]')
        p2.click('[data-act=begin]')
        p2.click('[data-state=off]')
        p2.wait_for_timeout(600)
        p2.reload()
        wait(p2, "typeof S !== 'undefined' && S")
        check(p2.evaluate('S.events.length') == 1, 'fresh %s diary saves and reopens' % NEW)
        br.close()
    check(not errors, 'no script errors (%s)' % errors[:3])
    srv.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)


def reminder_text_tests():
    """The service worker's notification text, run in Node."""
    js = r"""
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');
const ctx = { self: { addEventListener(){} , registration:{} }, indexedDB:{}, caches:{}, location:{}, URL, Request: function(){}, console };
vm.createContext(ctx); vm.runInContext(src, ctx);
const at9 = (y, m, d) => new Date(y, m - 1, d, 9, 0).getTime();
const rec = { v:2, lang:'en', visit:'2027-01-10', times:[at9(2027,1,7), at9(2027,1,8), at9(2027,1,9)] };
const out = [
  ctx.reminderText(rec, at9(2027,1,7), false),
  ctx.reminderText(rec, at9(2027,1,8) + 50*60000, false),
  ctx.reminderText(rec, at9(2027,1,9), true),
  ctx.reminderText(rec, at9(2027,1,9) + 3*3600000, false),
  ctx.reminderText({ v:1, doses:[{ t:540, label:'A', txt:'x' }] }, at9(2027,1,9), false),
  ctx.reminderText(Object.assign({}, rec, { visit:'' }), at9(2027,1,7), false),
];
console.log(JSON.stringify(out));
"""
    r = subprocess.run(['node', '-e', js, os.path.join(REPO, 'sw.js')], capture_output=True, text=True)
    if r.returncode:
        check(False, 'service worker loads in Node: ' + r.stderr[:300]); return
    o = json.loads(r.stdout)
    check(o[0] == 'Your clinic visit is in 3 days. Record how you feel in Masar today.', 'reminder 3 days before: ' + str(o[0]))
    check(o[1] == 'Your clinic visit is in 2 days. Record how you feel in Masar today.', 'reminder arriving 50 min late still has the right text')
    check(o[2] == 'موعد العيادة غداً. سجّل حالتك في مسار اليوم.', 'Arabic reminder the day before: ' + str(o[2]))
    check(o[3] is None, 'a push far from a reminder time is treated as "Send a test"')
    check(o[4] is None, 'old 1.0.1 dose records no longer produce dose alarms')
    check(o[5] and 'diary day' in o[5], 'reminder without a visit date (appointment soon): ' + str(o[5]))


if __name__ == '__main__':
    reminder_text_tests()
    main()
    print('\n%d failed' % len(fails) if fails else '\nall passed')
    sys.exit(1 if fails else 0)
