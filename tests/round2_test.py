"""Masar Round 2 test (1.0.4): share of the waking day, skipped doses, doses after midnight, smaller medication QR.

What it does:
  1. A day with 16 waking hours (4 h OFF, 1 h troublesome dyskinesia, 2 h non-troublesome): Trends shows
     25% OFF, 6% troublesome, 19% any dyskinesia, with MDS-UPDRS 4.3 = 1 and 4.1 = 1.
  2. With the clock at 00:40, the bedtime dose (10 PM) of the evening before is still on the dose list;
     tapping Taken counts it on the evening's day, and the clinic file keeps its clock time 00:40 with
     "after midnight". The new day's 10 PM dose is still open.
  3. A skipped dose goes into the clinic file (doses_skipped), the spreadsheet (dose_skipped) and the
     diary QR (skipped block), with its scheduled time.
  4. Medication QR: a short table stays a plain version 1 code (any Masar reads it) with empty trailing
     cells left out; a long table becomes a compressed version 2 code that Masar 1.0.4 reads back exactly.
Run from the repo root:  python3 tests/round2_test.py
"""
import datetime, functools, http.server, os, sys, threading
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


MEDS = """{ format:'movement-meds', version:1, issued:todayS(), columns:['8 AM','2 PM','10 PM'],
  meds:[ { name:'Levodopa/carbidopa 25/100', generic:'Sinemet', cells:['1','1',''] }, { name:'Levodopa CR 25/100', generic:'Sinemet CR', cells:['','','1'] } ] }"""


def main():
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=REPO))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%d/' % srv.server_address[1]
    errors = []
    with sync_playwright() as p:
        br = p.chromium.launch(**launch_args())

        def page(clock=None):
            ctx = br.new_context(viewport={'width': 390, 'height': 844}, service_workers='block')
            ctx.route('**/*workers.dev*', lambda r: r.abort())
            pg = ctx.new_page()
            pg.on('pageerror', lambda e: errors.append(str(e)))
            if clock:
                pg.clock.set_fixed_time(clock)
            pg.goto(url); pg.wait_for_timeout(800)
            pg.click('[data-act=skipinstall]'); pg.click('[data-wlang=en]'); pg.click('[data-act=begin]'); pg.wait_for_timeout(300)
            pg.click('[data-act=idnoted]')
            return ctx, pg

        # 1. waking-day share
        c1, p1 = page()
        r = p1.evaluate("""() => {
          const y = addDays(todayS(), -1); const pt = {};
          for (let i = 0; i < 48; i++) pt[i] = i < 16 ? 'sleep' : i < 24 ? 'off' : i < 26 ? 'ont' : i < 30 ? 'onm' : 'on';
          S.paint[y] = pt; ui.range = 7; ui.tab = 'trends'; render();
          const A = analyse(7); return { w:A.wake, txt:document.querySelector('#app').innerText };
        }""")
        w = r['w']
        check(round(w['off']) == 25 and round(w['ont']) == 6 and round(w['dys']) == 19, 'shares of the 16 waking hours: OFF 25%%, troublesome 6%%, any dyskinesia 19%% (%s)' % w)
        check('Share of your waking day' in r['txt'] and '4.3 (time in OFF): 1' in r['txt'] and '4.1 (time with dyskinesia): 1' in r['txt'], 'Trends shows the shares and the MDS-UPDRS 4.3 / 4.1 scores')
        band = p1.evaluate("[0, 10, 25, 26, 50, 51, 75, 76].map(updrsBand)")
        check(band == [0, 1, 1, 2, 2, 3, 3, 4], 'score bands: 0 none, 1 up to 25%%, 2 to 50%%, 3 to 75%%, 4 above (%s)' % band)
        p1.evaluate("S.profile.lang = 'ar'; render()")
        check('نسبتها من ساعات يقظتك' in p1.inner_text('#app'), 'the card in Arabic')
        c1.close()

        # 2-3. 00:40: the evening's bedtime dose; a skipped dose
        t0040 = (datetime.datetime.now() + datetime.timedelta(days=1)).replace(hour=0, minute=40, second=0, microsecond=0)
        c2, p2 = page(clock=t0040)
        p2.evaluate("S.meds = " + MEDS + "; S.meds.times = [null, null, null]; render()")
        dd = p2.evaluate("doseDayS()"); cal = p2.evaluate("todayS()")
        check(dd < cal, 'at 00:40 the dose day is still the evening before (%s, calendar %s)' % (dd, cal))
        p2.click('[data-take="2"]'); p2.wait_for_timeout(200)
        p2.click('[data-take="2"][data-when2=now]'); p2.wait_for_timeout(300)
        p2.click('[data-skip="1"]'); p2.wait_for_timeout(300)
        x = p2.evaluate("(() => { const x = clinicExport(); return { d:x.days.find(q => q.date === doseDayS()), n:dosesOn(todayS()).length, t:dosesOn(doseDayS()).length }; })()")
        check(x['t'] == 1 and x['n'] == 0, 'the 00:40 bedtime dose counts on the evening before, not on the new day')
        tk = x['d']['doses_taken']
        check(tk and tk[0]['time'] == '00:40' and tk[0].get('after_midnight') is True and tk[0]['column'] == '10 PM', 'clinic file: 00:40, after midnight, 10 PM column (%s)' % tk)
        sk = x['d']['doses_skipped']
        check(sk == [{'time': '14:00', 'column': '2 PM'}], 'clinic file lists the skipped 2 PM dose (%s)' % sk)
        csv = p2.evaluate('clinicCSV()')
        check('"dose_skipped"' in csv and '"after midnight"' in csv, 'spreadsheet rows for the skipped dose and the after-midnight dose')
        q = p2.evaluate("""(() => { const x = clinicExport(), r = MasarLink.fromExport(x), dd = doseDayS();
            const back = MasarLink.decDiary(MasarLink.encDiary(S.profile.id, r.days)).days.find(q => q.date === dd);
            return { d:back.d, k:back.k, file:MasarLink.toExport(r.did, r.days).days.find(q => q.date === dd).doses_taken }; })()""")
        check(q['k'] == [{'t': '14:00', 'c': ''}] and q['d'] == [{'t': '24:40', 'c': ''}], 'diary QR carries the skipped dose and the 00:40 dose as 24:40 (%s, %s)' % (q['k'], q['d']))
        check(q['file'][0]['time'] == '00:40' and q['file'][0]['after_midnight'], 'and back to 00:40 after midnight in a file')
        p2.evaluate("ui.tab = 'trends'; render()")
        c2.close()

        # 4. medication QR
        c3, p3 = page()
        m = p3.evaluate("""async () => {
          const small = { columns:['8 AM','2 PM','8 PM'], meds:[ { name:'Levodopa', generic:'Sinemet', cells:['1','',''] } ], issued:'2026-12-30', did:'' };
          const s = await MasarLink.encMedsSmall(small), sd = MasarLink.decMeds(s.bytes);
          const big = { columns:['6 AM','8 AM','10 AM','12 PM','2 PM','4 PM','6 PM','Bedtime'], issued:'2026-12-30', did:'4123456789', meds:[] };
          for (let i = 0; i < 16; i++) big.meds.push({ name:'Levodopa/carbidopa 25/100 tablet ' + i, generic:'Sinemet brand ' + i, cells:['1','','1','','1','','1',''] });
          const b = await MasarLink.encMedsSmall(big), bd = await MasarLink.decMedsAny(b.bytes), plain = MasarLink.encMeds(big);
          return { sv:s.version, cells:sd.table.meds[0].cells, sraw:new TextDecoder().decode(s.bytes.slice(3)), bv:b.version, bl:b.bytes.length, pl:plain.length,
                   same: JSON.stringify(bd.table.meds) === JSON.stringify(big.meds.map(x => ({ name:x.name, generic:x.generic, cells:x.cells.slice(0, 7) }))), did:bd.did, kind:MasarLink.kind(b.bytes) };
        }""")
        check(m['sv'] == 1 and '["1"]' in m['sraw'], 'short table: plain version 1 code, empty trailing cells left out (%s)' % m['sraw'][-40:])
        check(m['cells'] == ['1'], 'Masar reads the shortened row')
        check(m['bv'] == 2 and m['bl'] < m['pl'] * 0.6, 'long table: compressed version 2, %d bytes instead of %d' % (m['bl'], m['pl']))
        check(m['same'] and m['did'] == '4123456789' and m['kind'] == 'meds', 'Masar reads the compressed code back exactly, with the diary ID')
        c3.close()
        br.close()
    srv.shutdown()
    check(not errors, 'no script errors (%s)' % errors[:3])


if __name__ == '__main__':
    main()
    print('\n%d failed' % len(fails) if fails else '\nall passed')
    sys.exit(1 if fails else 0)
