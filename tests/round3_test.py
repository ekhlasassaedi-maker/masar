"""Masar Round 3 test (1.0.5): updates at launch, reminder time setting, backup password, spreadsheet guard.

What it does:
  1. Update at launch: installs this version, records a diary, then a newer version appears on the server.
     Opening the app again (no tap) puts the new version in by itself and keeps the diary. A version that
     appears after the patient has started tapping shows the "Update now" bar instead.
  2. Reminder time: Me & sharing › Appointment reminder › Reminder time set to 7:30 AM; the reminder plan
     uses 7:30 on the 3 diary days and the text says 7:30.
  3. Backup password: mismatched passwords are refused; a backup saved with a password holds no readable
     diary or nickname; restoring it on the first screen of a new browser asks for the password, refuses a
     wrong one, and with the right one restores the same diary ID and entries.
  4. Spreadsheet: a dose column called "=HYPERLINK(...)" is written as text, not as a formula.
Run from the repo root:  python3 tests/round3_test.py
"""
import http.server, json, os, re, shutil, sys, tempfile, threading, time
from playwright.sync_api import sync_playwright

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_FILES = ['index.html', 'app.js', 'config.js', 'styles.css', 'manifest.webmanifest', 'sw.js', 'lib', 'fonts', 'icons']
fails = []


def check(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond:
        fails.append(what)


def launch_args():
    exe = os.environ.get('CHROME') or ('/usr/bin/google-chrome' if os.path.exists('/usr/bin/google-chrome') else None)
    return {'executable_path': exe, 'args': ['--no-sandbox']} if exe else {}


def wait(pg, expr, timeout=20000):
    end = time.time() + timeout / 1000
    while time.time() < end:
        try:
            if pg.evaluate('() => { try { return !!(' + expr + '); } catch (e) { return false; } }'):
                return True
        except Exception:
            pass
        pg.wait_for_timeout(200)
    return False


def build(dst, version, later=0):
    """a copy of this branch's app, optionally relabelled as another version; 'later' moves the file dates on,
    so the test server does not answer "not modified" when the phone checks for a new version"""
    os.makedirs(dst)
    for f in APP_FILES:
        s = os.path.join(REPO, f)
        (shutil.copytree if os.path.isdir(s) else shutil.copy)(s, os.path.join(dst, f))
    if version:
        for f, a, b in [('app.js', r"const APP_VERSION = '[\d.]+'", "const APP_VERSION = '%s'" % version),
                        ('sw.js', r"const VERSION = 'masar-[\d.]+'", "const VERSION = 'masar-%s'" % version)]:
            p = os.path.join(dst, f); s = open(p, encoding='utf-8').read(); open(p, 'w', encoding='utf-8').write(re.sub(a, b, s))
    for root, _, files in os.walk(dst):
        for f in files:
            t = time.time() + later; os.utime(os.path.join(root, f), (t, t))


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
    cur, v6, v7 = [os.path.join(tmp, x) for x in ('cur', 'v6', 'v7')]
    build(cur, None); build(v6, '9.0.6', 100); build(v7, '9.0.7', 200)
    Root.path = cur
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%d/' % srv.server_address[1]
    errors = []
    with sync_playwright() as p:
        br = p.chromium.launch(**launch_args())
        # 1. update at launch
        ctx = br.new_context(viewport={'width': 390, 'height': 844})
        ctx.route('**/*workers.dev*', lambda r: r.abort())
        pg = ctx.new_page()
        pg.on('pageerror', lambda e: errors.append(str(e)))
        pg.goto(url)
        wait(pg, 'navigator.serviceWorker.controller'); pg.wait_for_timeout(1500)
        wait(pg, "typeof APP_VERSION === 'string'")
        mine = pg.evaluate('APP_VERSION')
        pg.click('[data-act=skipinstall]'); pg.click('[data-act=begin]'); pg.wait_for_timeout(300)
        pg.click('[data-act=idnoted]'); pg.click('[data-state=off]'); pg.wait_for_timeout(800)
        did = pg.evaluate('S.profile.id')
        Root.path = v6
        pg.reload()   # the patient opens Masar again and does not tap anything
        ok = wait(pg, "typeof APP_VERSION === 'string' && APP_VERSION === '9.0.6' && typeof S !== 'undefined' && S", 25000)
        check(ok, 'opened again with a new version on the server: it is put in by itself (%s -> %s)' % (mine, pg.evaluate('typeof APP_VERSION === "string" ? APP_VERSION : "?"')))
        check(ok and pg.evaluate('S.profile.id') == did and pg.evaluate('S.events.length') == 1, 'same diary ID and entry after the automatic update')
        check(not pg.query_selector('[data-act=update]'), 'no "Update now" bar was needed')
        pg.wait_for_timeout(21000)    # well into the session
        pg.click('[data-tab=meds]'); pg.wait_for_timeout(300)
        Root.path = v7
        pg.evaluate('navigator.serviceWorker.getRegistration().then(r => r.update())')
        try:
            pg.wait_for_selector('[data-act=update]', timeout=15000); bar = True
        except Exception:
            bar = False
        check(bar and pg.evaluate('APP_VERSION') == '9.0.6', 'a version found while the patient is using the app waits for "Update now"')
        ctx.close()

        # 2-4. one diary, fresh browser
        Root.path = cur
        c2 = br.new_context(viewport={'width': 390, 'height': 844}, accept_downloads=True, permissions=['notifications'])
        c2.route('**/*workers.dev*', lambda r: r.abort())
        # headless Chrome reports notifications as blocked; a phone that has not been asked yet reports "default"
        c2.add_init_script("try { Object.defineProperty(Notification, 'permission', { get: () => 'default' }); } catch (e) {}")
        p2 = c2.new_page(); p2.on('pageerror', lambda e: errors.append(str(e)))
        p2.goto(url); wait(p2, 'navigator.serviceWorker.controller'); p2.wait_for_timeout(1500); wait(p2, "typeof APP_VERSION === 'string'")
        p2.click('[data-act=skipinstall]'); p2.click('[data-wlang=en]'); p2.fill('#w_name', 'Secret nickname'); p2.click('[data-act=begin]'); p2.wait_for_timeout(300)
        p2.click('[data-act=idnoted]'); p2.click('[data-state=on]'); p2.wait_for_timeout(300)
        p2.evaluate("S.settings.visit = addDays(todayS(), 10); ui.tab = 'me'; render()")
        p2.wait_for_selector('#remat')
        p2.fill('#remat', '07:30'); p2.dispatch_event('#remat', 'change'); p2.wait_for_timeout(300)
        plan = p2.evaluate("pushPlan().once.map(ms => { const d = new Date(ms); return d.getHours() * 60 + d.getMinutes(); })")
        check(p2.evaluate('S.settings.remindAt') == 450 and plan == [450, 450, 450], 'reminder time 7:30 AM: plan has 3 reminders at 7:30 (%s)' % plan)
        check('7:30 AM' in p2.inner_text('#app'), 'the reminder text shows 7:30 AM')

        # backup password
        p2.click('text=Protect the backup with a password')
        p2.fill('#bkpw', 'tulip-42'); p2.fill('#bkpw2', 'tulip-43'); p2.click('[data-act=backup]'); p2.wait_for_timeout(300)
        check('not the same' in p2.inner_text('#app'), 'two different passwords are refused')
        p2.fill('#bkpw', 'tulip-42'); p2.fill('#bkpw2', 'tulip-42')
        with p2.expect_download() as dl:
            p2.click('[data-act=backup]')
        bk = os.path.join(tmp, 'locked.json'); dl.value.save_as(bk)
        raw = open(bk, encoding='utf-8').read(); j = json.loads(raw)
        check(j.get('format') == 'movement-diary-backup-locked' and 'Secret nickname' not in raw and did not in raw and '"events"' not in raw,
              'locked backup: no readable nickname, diary ID or entries')
        did2 = p2.evaluate('S.profile.id'); nev = p2.evaluate('S.events.length')

        # spreadsheet guard
        csv = p2.evaluate("""(() => { S.meds = { format:'movement-meds', version:1, issued:todayS(), columns:['=HYPERLINK("x")'], meds:[{ name:'A', generic:'', cells:['1'] }], times:[480] };
            S.events.push({ ts:dayStart(doseDayS()) + 480 * MIN, k:'dose', col:0, head:'=HYPERLINK("x")', at:480 }); sortEv(); return clinicCSV(); })()""")
        check('"\'=HYPERLINK(""x"")"' in csv, 'spreadsheet keeps =HYPERLINK as text')
        c2.close()

        c3 = br.new_context(viewport={'width': 390, 'height': 844}, service_workers='block')
        p3 = c3.new_page(); p3.on('pageerror', lambda e: errors.append(str(e)))
        p3.goto(url); wait(p3, "typeof APP_VERSION === 'string'")
        p3.set_input_files('#restorew', bk); p3.wait_for_timeout(300)
        check(p3.query_selector('#ulpw_w') is not None, 'first screen asks for the backup password')
        p3.fill('#ulpw_w', 'wrong'); p3.click('[data-act=unlock]'); p3.wait_for_timeout(1500)
        check('Wrong password' in p3.inner_text('#app') or 'كلمة المرور خاطئة' in p3.inner_text('#app'), 'a wrong password is refused')
        p3.fill('#ulpw_w', 'tulip-42'); p3.click('[data-act=unlock]'); p3.wait_for_timeout(1500)
        p3.click('[data-act=wrestoreyes]'); p3.wait_for_timeout(500)
        check(p3.evaluate('S && S.profile.id') == did2 and p3.evaluate('S.events.length') == nev, 'right password: same diary ID and entries restored')
        c3.close()
        br.close()
    srv.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
    check(not errors, 'no script errors (%s)' % errors[:3])


if __name__ == '__main__':
    main()
    print('\n%d failed' % len(fails) if fails else '\nall passed')
    sys.exit(1 if fails else 0)
