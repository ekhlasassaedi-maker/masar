"""Masar Round 1 test (1.0.3): restore a backup from the first screen, carried time, "When did you wake up?".

What it does, as a patient would:
  1. Starts a diary in one test browser, records two states and saves a backup file.
  2. Opens Masar in a second, empty browser. On the first screen (the install page), taps
     "I already have a diary – restore my backup", chooses the backup, and confirms.
     Checks: the diary ID is the one in the backup, no second ID was made, the entries are back,
     and the note to switch the appointment reminder on again shows. A file that is not a backup
     is refused with "This is not a Masar backup" and the first screen stays.
  3. Carried time: a tap marks its own half-hour "live", the half-hours after it until the next tap
     are "carried", and painted half-hours stay "filled in later". The clinic file is version 2
     with these sources, and the diary QR carries them to the clinic.
  4. On a diary day (the 3 days before the visit) a tap carries 2 hours instead of 3.
  5. "When did you wake up?" appears on a diary day after the first tap of the morning, refuses a
     time after that tap, saves the wake-up state as "filled in later", and is not asked again that
     day. It is not asked on an ordinary day. Arabic and English.
Run from the repo root:  python3 tests/round1_test.py
"""
import datetime, functools, http.server, json, os, sys, tempfile, threading
from playwright.sync_api import sync_playwright

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
fails = []


def check(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond:
        fails.append(what)


def launch_args():
    exe = os.environ.get('CHROME') or ('/usr/bin/google-chrome' if os.path.exists('/usr/bin/google-chrome') else None)
    return {'executable_path': exe, 'args': ['--no-sandbox']} if exe else {}


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def wait(pg, expr, timeout=15000):
    end = datetime.datetime.now() + datetime.timedelta(milliseconds=timeout)
    while datetime.datetime.now() < end:
        try:
            if pg.evaluate('() => { try { return !!(' + expr + '); } catch (e) { return false; } }'):
                return
        except Exception:
            pass
        pg.wait_for_timeout(200)
    raise TimeoutError(expr)


def main():
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=REPO))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%d/' % srv.server_address[1]
    tmp = tempfile.mkdtemp()
    errors = []
    with sync_playwright() as p:
        br = p.chromium.launch(**launch_args())

        def page(clock=None):
            ctx = br.new_context(viewport={'width': 390, 'height': 844}, accept_downloads=True, service_workers='block')
            ctx.route('**/*workers.dev*', lambda r: r.abort())
            pg = ctx.new_page()
            pg.on('pageerror', lambda e: errors.append(str(e)))
            if clock:
                pg.clock.set_fixed_time(clock)
            pg.goto(url)
            wait(pg, "typeof APP_VERSION === 'string'")
            return ctx, pg

        # 1. a diary with a backup
        c1, p1 = page()
        p1.click('[data-act=skipinstall]'); p1.fill('#w_name', 'Nickname'); p1.click('[data-act=begin]'); p1.wait_for_selector('[data-act=idnoted]')
        check('Write down your diary ID' in p1.inner_text('#app') or 'اكتب رقم مذكرتك' in p1.inner_text('#app'), 'a new diary shows "Write down your diary ID"')
        p1.click('[data-act=idnoted]')
        p1.click('[data-state=off]'); p1.wait_for_timeout(200); p1.click('[data-state=on]'); p1.wait_for_timeout(500)
        did = p1.evaluate('S.profile.id'); n_ev = p1.evaluate('S.events.length')
        p1.click('[data-tab=me]')
        with p1.expect_download() as dl:
            p1.click('[data-act=backup]')
        bk = os.path.join(tmp, 'backup.json'); dl.value.save_as(bk)
        check(json.load(open(bk))['profile']['id'] == did, 'backup file saved with diary ID %s' % did)

        # 2. restore from the first screen of a new install
        c2, p2 = page()
        p2.wait_for_selector('#restorew', state='attached')
        check('restore my backup' in p2.inner_text('#app') or 'استعادة نسختي الاحتياطية' in p2.inner_text('#app'), 'install page offers "I already have a diary – restore my backup"')
        bad = os.path.join(tmp, 'bad.json'); open(bad, 'w').write('{"format":"movement-meds"}')
        p2.set_input_files('#restorew', bad); p2.wait_for_timeout(400)
        txt = p2.inner_text('#app')
        check(('not a Masar backup' in txt or 'ليس نسخة احتياطية' in txt) and p2.evaluate('S === null'), 'a wrong file is refused and the first screen stays')
        p2.set_input_files('#restorew', bk); p2.wait_for_timeout(400)
        check(did[:3] in p2.inner_text('#app') and p2.evaluate('S === null'), 'confirmation names the backup diary ID; nothing made before confirming')
        p2.click('[data-act=wrestoreyes]'); p2.wait_for_timeout(500)
        r = p2.evaluate("({ id:S.profile.id, n:S.events.length, push:!!S.settings.push, rem:S.settings.remAgain, name:S.profile.name })")
        check(r['id'] == did, 'restored diary keeps its ID (%s)' % r['id'])
        check(r['n'] == n_ev, 'restored entries: %d of %d' % (r['n'], n_ev))
        check(not r['push'] and r['rem'], 'no copied reminder registration; note to switch the reminder on again')
        today = p2.inner_text('#app')
        check('Your diary is back' in today or 'عادت مذكرتك' in today, 'Today shows "Your diary is back" with the reminder note')
        check('Write down your diary ID' not in today and 'اكتب رقم مذكرتك' not in today, 'no "write down your ID" card after a restore')
        p2.reload(); wait(p2, 'typeof S !== "undefined" && S')
        check(p2.evaluate('S.profile.id') == did, 'still the same ID after reopening; no second ID made')
        p2.click('[data-act=remagain]'); p2.wait_for_timeout(300)
        check(p2.evaluate('ui.tab') == 'me', '"Open Me & sharing" goes to the reminder settings')
        c1.close(); c2.close()

        # 3. carried, live and filled-in-later sources
        c3, p3 = page()
        p3.click('[data-act=skipinstall]'); p3.click('[data-act=begin]')
        res = p3.evaluate("""() => {
          const y = addDays(todayS(), -1), b = dayStart(y);
          S.events = [ { ts:b + 8 * 3600e3 + 10 * MIN, k:'s', s:'off', tags:[], src:'live' },
                       { ts:b + 9 * 3600e3, k:'s', s:'on', tags:[], src:'live' } ];
          S.paint[y] = { 30:'ont', 31:'ont' }; sortEv();
          const d = deriveDay(y), x = clinicExport(), day = x.days.find(q => q.date === y);
          const link = MasarLink.decDiary(MasarLink.encDiary(S.profile.id, MasarLink.fromExport(x).days));
          return { src:d.src, ver:x.version, sources:Object.keys(x.sources || {}), file:day.source, r:link.days.find(q => q.date === y).r };
        }""")
        s = res['src']
        check(s[16] == 'live' and s[17] == 'carried', '08:10 tap: 8:00 half-hour live, 8:30 carried (%s, %s)' % (s[16], s[17]))
        check(s[18] == 'live' and all(v == 'carried' for v in s[19:24]) and s[24] is None, '09:00 tap carries 3 hours, to 12:00, marked carried')
        check(s[30] == 'recall' and s[31] == 'recall', 'painted half-hours stay "filled in later"')
        check(res['ver'] == 2 and res['sources'] == ['live', 'carried', 'recall'], 'clinic file is version 2 and lists its sources')
        check(res['file'][17] == 'carried' and res['file'][16] == 'live', 'clinic file carries "carried" per half-hour')
        check(res['r'][16] == 'L' and res['r'][17] == 'C' and res['r'][30] == 'R', 'diary QR keeps live / carried / filled-in-later (%s)' % res['r'][16:32])
        csv = p3.evaluate('clinicCSV()')
        check('"carried"' in csv, 'spreadsheet shows carried rows')
        a = p3.evaluate("(() => { const A = analyse(2); S.profile.lang = 'en'; return { live:A.live, carried:A.carried, rec:A.rec, txt:t('p_src', { p:1, c:2, r:3 }) }; })()")
        check(a['live'] == 2 and a['carried'] == 6 and a['rec'] == 10, 'Trends counts tapped (2), carried (6) and filled-in-later half-hours separately: %s' % a)
        check('carried on' in a['txt'], 'Trends note wording: ' + a['txt'])
        c3.close()

        # 4-5. diary day: 2-hour carry and the wake-up question (fixed clock 09:30 local)
        nine = datetime.datetime.now().replace(hour=9, minute=30, second=0, microsecond=0)
        c4, p4 = page(clock=nine)
        p4.click('[data-act=skipinstall]'); p4.click('[data-wlang=en]'); p4.click('[data-act=begin]')
        p4.click('[data-act=idnoted]')
        p4.click('[data-state=on]'); p4.wait_for_timeout(300)
        check(p4.evaluate("S.events[S.events.length - 1].carry") is None, 'ordinary day: a tap carries the usual 3 hours')
        check('When did you wake up' not in p4.inner_text('#app'), 'ordinary day: no wake-up question')
        p4.evaluate("S.events = []; S.settings.visit = addDays(todayS(), 2); render()")
        check(p4.evaluate("mode().k") == 'visit', 'visit in 2 days: today is a diary day')
        p4.click('[data-state=off]'); p4.wait_for_timeout(300)
        check(p4.evaluate("S.events[S.events.length - 1].carry") == 120, 'diary day: a tap carries 2 hours')
        app = p4.inner_text('#app')
        check('When did you wake up today?' in app and 'How were you when you woke?' in app, 'diary day: wake-up question after the first tap')
        p4.fill('#wk_t', '10:00'); p4.click('[data-wstate=off]'); p4.click('[data-act=wakesave]'); p4.wait_for_timeout(200)
        check('before your first entry' in p4.inner_text('#wk_err'), 'a wake time after the first tap is refused')
        p4.fill('#wk_t', '06:00'); p4.click('[data-wstate=off]'); p4.click('[data-act=wakesave]'); p4.wait_for_timeout(400)
        d = p4.evaluate("(() => { const d = deriveDay(todayS()); return { s:d.slots, r:d.src, w:S.settings.wake[todayS()], f:clinicExport().days.find(x => x.date === todayS()).woke }; })()")
        check(d['w'] == 360 and d['f'] == '06:00', 'wake-up time saved (06:00) and in the clinic file')
        check(d['s'][12] == 'off' and d['r'][12] == 'recall', '06:00 OFF on waking, marked "filled in later"')
        check(all(x == 'carried' for x in d['r'][13:16]) and d['s'][16] is None, 'the wake-up state carries 2 hours on a diary day, then the day is blank until the tap')
        check(d['r'][19] == 'live' and d['s'][19] == 'off', 'the 09:30 tap stays live')
        check('When did you wake up' not in p4.inner_text('#app'), 'not asked again the same day')
        p4.evaluate("delete S.settings.wake[todayS()]; S.profile.lang = 'ar'; render()")
        check('متى استيقظت اليوم؟' in p4.inner_text('#app') and 'كيف كانت حالتك حين استيقظت؟' in p4.inner_text('#app'), 'the question in Arabic')
        p4.click('[data-act=wakeskip]'); p4.wait_for_timeout(200)
        check('متى استيقظت' not in p4.inner_text('#app') and p4.evaluate("S.settings.wake[todayS()]") == 'skip', '"Skip today" hides it for the day')
        for tab in ['today', 'meds', 'trends', 'me']:
            p4.evaluate("t => { ui.tab = t; render(); }", tab)
            w = p4.evaluate('document.documentElement.scrollWidth')
            check(w <= 390, 'page "%s" fits a phone width (%d px)' % (tab, w))
        c4.close()
        br.close()
    srv.shutdown()
    check(not errors, 'no script errors (%s)' % errors[:3])


if __name__ == '__main__':
    main()
    print('\n%d failed' % len(fails) if fails else '\nall passed')
    sys.exit(1 if fails else 0)
