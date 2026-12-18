#!/usr/bin/env python3
# --- Revised 3-Clause BSD License ---
# Copyright Semtech Corporation 2022. All rights reserved.
#
# Redistribution and use in source and binary forms, with or without modification,
# are permitted provided that the following conditions are met:
#
#     * Redistributions of source code must retain the above copyright notice,
#       this list of conditions and the following disclaimer.
#     * Redistributions in binary form must reproduce the above copyright notice,
#       this list of conditions and the following disclaimer in the documentation
#       and/or other materials provided with the distribution.
#     * Neither the name of the Semtech corporation nor the names of its
#       contributors may be used to endorse or promote products derived from this
#       software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND
# ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
# WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
# DISCLAIMED. IN NO EVENT SHALL SEMTECH CORPORATION. BE LIABLE FOR ANY DIRECT,
# INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING,
# BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
# DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF
# LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE
# OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF
# ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
"""
profileexport.py - turn a gateway's station log into a sync profile for the simulator.

    profileexport.py [options] station.log [station.log.1 ...] > profile.txt

The log needs the per-sample debug line of timesync.c, i.e. station_conf "log_level" with
SYN:DEBUG (e.g. "INFO,SYN:DEBUG"). The profile has one line per MCU/SX130X time sync, in order:

    <error_us> <quality_us>   [# filled | # first]

which STATION_TEST_SYNC_NOISE_FILE replays (see ral_getTimesync in src/ral_lgw.c): the error
shifts the simulated counter read, the quality replaces the simulator's read time.

How the errors are found. Each logged drift sample is

    drift_i = true + (e_i - e_ref) / dt_i

where e is the timing error of a sync (us), ref is the sync the drift check held as reference
and true is the real MCU/SX130X oscillator drift. Which sync the reference was follows from the
logged excessive count (and, from builds that log it, "replacing it"), so e_i is solved sample by
sample, starting at 0 for each radio session's first sync; true is the rolling median drift. The
errors are then taken relative to their rolling median, so each line is how far that sync was
off compared to its neighbours. Absolute errors cannot be recovered from the log.

Syncs the quality filter dropped are in the log only with their quality ("Time sync rejected",
VERBOSE, included in SYN:DEBUG). Their error is unknown: it is filled in with the error of an
accepted sync of similar quality (relative to the median), and the line is marked "# filled".

The raw drift found (median of true) is written into the header: pass it to the simulator with
STATION_TEST_RAW_DRIFT_PPM.

Options:
    --list            only list the radio sessions found (start, syncs, process start)
    --session N|all   radio sessions to export (0-based, in log order), default all
    --skip-start S    leave out each session's first S seconds (default 0); use ~60 for a
                      steady-state profile - the syncs right after a radio start are different
    --from N          start at the Nth exported sync (default 0)
    --count N         export at most N syncs
    --scale K         divide the errors by K, for a sync interval K times shorter than the
                      recorded one (same drift in ppm); quality is not scaled
    --ref-rule R      how the recording build replaced the drift reference: 'logged' (logs
                      "replacing it"), 'mod3' (68437c4: every 3rd excessive retry) or 'none'
                      (before 68437c4). Default: 'logged' if the log has such a line, else 'mod3'.
"""
import os
import re
import sys
import random
import statistics
from datetime import datetime

QUICK_RETRIES = 3
TS = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) ')
SAMPLE = re.compile(r'MCU/SX130X#0 drift sample: ([-+][\d.]+)ppm \(system clock [-+][\d.]+ppm\) '
                    r'over (\d+)us quality=(-?\d+)/\d+ '
                    r'(?:threshold=[\d.]+ppm|median=[-+][\d.]+ppm max_dev=[\d.]+ppm) excessive=(\d+)')
REJECT = re.compile(r'Time sync rejected: quality=(-?\d+) ')
# start of a radio session: the next sync is the drift check's first reference
SESSION = re.compile(r'Concentrator started|SX130X#0 session changed')


def ts (l):
    return datetime.strptime(TS.match(l).group(1), '%Y-%m-%d %H:%M:%S.%f').timestamp()


def parse (files):
    lines = []
    for fn in files:
        with open(fn, errors='replace') as f:
            lines += [l for l in f if TS.match(l)]
    lines.sort(key=lambda l: l[:23])   # rotated files: keep time order
    sessions, cur, logged_repl, version, proc = [], None, False, None, False
    for l in lines:
        if 'Station Ver' in l:
            version = version or l[24:].strip()
            if '[SYS:' in l or '[S00:' not in l:
                proc = True                   # station process (re)started, not just a slave
        if SESSION.search(l):
            # 'Concentrator started' is followed by 'session changed' for the same first sync
            if cur is None or any(x['kind'] != 'first' for x in cur):
                cur = [dict(kind='first', t=ts(l), q=None, proc=proc)]
                sessions.append(cur)
                proc = False
            continue
        if cur is None:
            continue
        m = SAMPLE.search(l)
        if m:
            d, dus, q, exc = m.groups()
            cur.append(dict(kind='acc', t=ts(l), drift=float(d), dt=int(dus) / 1e6, q=abs(int(q)),
                            exc=int(exc), wrap=False, replaced=False))
            continue
        m = REJECT.search(l)
        if m:
            cur.append(dict(kind='rej', t=ts(l), q=abs(int(m.group(1)))))
            continue
        acc = [x for x in cur if x['kind'] == 'acc']
        if 'MCU/SX130X drift stats' in l and acc:
            acc[-1]['wrap'] = True            # check skipped, reference kept
        elif 'but not with the drift reference - replacing it' in l and acc:
            acc[-1]['replaced'] = True
            logged_repl = True
    return [s for s in sessions if len(s) > 1], logged_repl, version


def reconstruct (sess, rule):
    """Fill x['e'] (us, relative to the session's first sync) and x['true'] (ppm)."""
    acc = [x for x in sess if x['kind'] == 'acc']
    drifts = [x['drift'] for x in acc]
    for i, x in enumerate(acc):
        x['true'] = statistics.median(drifts[max(0, i - 40):i + 41])
    sess[0]['e'] = e_ref = 0.0
    for i, x in enumerate(acc):
        x['e'] = e_ref + (x['drift'] - x['true']) * x['dt']   # ppm * s = us
        nxt = acc[i + 1]['exc'] if i + 1 < len(acc) else None
        excessive = nxt is not None and nxt == x['exc'] + 1
        if x['wrap']:
            continue
        if not excessive:
            e_ref = x['e']
        elif rule == 'logged' and x['replaced']:
            e_ref = x['e']
        elif rule == 'mod3' and (x['exc'] + 1) % QUICK_RETRIES == 0:
            e_ref = x['e']


def detrend (sess):
    known = [x for x in sess if x['kind'] != 'rej']
    es = [x['e'] for x in known]
    for i, x in enumerate(known):
        x['en'] = x['e'] - statistics.median(es[max(0, i - 40):i + 41])


def fill (sess, rnd):
    """Rejected syncs: error of a random accepted sync in the same quality band."""
    acc = [x for x in sess if x['kind'] == 'acc']
    med = statistics.median(x['q'] for x in acc)
    edges = (1.1, 1.5, 3.0, float('inf'))
    band = lambda q: next(i for i, e in enumerate(edges) if q <= e * med)
    pool = {}
    for x in acc:
        pool.setdefault(band(x['q']), []).append(x['en'])
    sess[0]['q'] = int(med)
    for x in sess:
        if x['kind'] == 'rej':
            b = band(x['q'])
            while b not in pool:
                b -= 1          # no accepted sync that slow: take the closest slower band there is
            x['en'] = rnd.choice(pool[b])
    return med


def main (argv):
    if '--list' in argv:
        argv = [a for a in argv if a != '--list']
        sessions, _, version = parse(argv)
        print('# %s' % version)
        for k, s in enumerate(sessions):
            print('session %2d  %s  %5d syncs  %5.1f min  %s' % (
                k, datetime.fromtimestamp(s[0]['t']).strftime('%Y-%m-%d %H:%M:%S'), len(s),
                (s[-1]['t'] - s[0]['t']) / 60, 'station process start' if s[0]['proc'] else ''))
        return
    opts = {'--session': 'all', '--skip-start': '0', '--from': '0', '--count': '0',
            '--scale': '1', '--ref-rule': None}
    files = []
    it = iter(argv)
    for a in it:
        if a in opts:
            opts[a] = next(it)
        elif a.startswith('-'):
            sys.exit(__doc__)
        else:
            files.append(a)
    if not files:
        sys.exit(__doc__)
    sessions, logged_repl, version = parse(files)
    rule = opts['--ref-rule'] or ('logged' if logged_repl else 'mod3')
    if not sessions:
        sys.exit('no MCU/SX130X drift samples found - was the log written with SYN:DEBUG?')
    rnd = random.Random(1)
    out, trues, meds = [], [], []
    sel = range(len(sessions)) if opts['--session'] == 'all' else [int(opts['--session'])]
    for k in sel:
        sess = sessions[k]
        reconstruct(sess, rule)
        detrend(sess)
        meds.append(fill(sess, rnd))
        trues += [x['true'] for x in sess if x['kind'] == 'acc']
        t0 = sess[0]['t']
        out += [x for x in sess if x['t'] - t0 >= float(opts['--skip-start'])]
    out = out[int(opts['--from']):]
    if int(opts['--count']):
        out = out[:int(opts['--count'])]
    scale = float(opts['--scale'])
    qs = sorted(x['q'] for x in out)
    pct = lambda p: qs[min(len(qs) - 1, int(p / 100 * len(qs)))]
    print('# sync profile for STATION_TEST_SYNC_NOISE_FILE: <error_us> <quality_us>')
    print('# from: %s' % ' '.join(os.path.basename(f) for f in files))
    if version:
        print('# station: %s' % version)
    print('# options: %s  reference rule: %s' % (' '.join('%s %s' % kv for kv in opts.items() if kv[1]), rule))
    print('# %d syncs from %d radio session(s): %d accepted, %d dropped by the quality filter (error filled)'
          % (len(out), len(sel), sum(x['kind'] == 'acc' for x in out), sum(x['kind'] == 'rej' for x in out)))
    print('# quality us: p50 %d p90 %d max %d' % (pct(50), pct(90), qs[-1]))
    print('# raw_drift_ppm %.1f  (median MCU/SX130X drift - STATION_TEST_RAW_DRIFT_PPM)' % statistics.median(trues))
    for x in out:
        mark = '  # filled' if x['kind'] == 'rej' else '  # first' if x['kind'] == 'first' else ''
        print('%.1f %d%s' % (x['en'] / scale, x['q'], mark))


if __name__ == '__main__':
    main(sys.argv[1:])
