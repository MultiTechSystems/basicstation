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

import os
import re
import sys
import time
import asyncio
from asyncio import subprocess

import logging
logger = logging.getLogger('test2-sync-profile')

import tcutils as tu
import simutils as su
import testutils as tstu

# Replays MCU/SX130X time syncs recorded on gateways (profileexport.py: timing error and
# measurement time per sync) through the simulator, one profile after the other, each in a fresh
# station process. Each profile starts at a station process start on the gateway, so the quality
# filter sees what it saw there: the replay must drop as many syncs as the gateway did.
#
#  mtcdt-restart-x5.txt   MTCDT (mPower 6.3.5, ARM926), restart after SIGTERM: the first sync was
#                         off by +1.3ms, the third by +4.0ms (9ms measurement). 68437c4 took the
#                         third as new drift reference and ran into 6 retries (driftstuck).
#
# Profiles are recorded at TIMESYNC_RADIO_INTV 2.1s and replayed at 420ms, errors scaled by 1/5.

PROFILES = [
    # file, raw drift ppm (from the profile header)
    ('mtcdt-restart-x5.txt', '-5.6'),
]
INTV = '"420ms"'
MAXTIME = 150.0

muxs = None
procs = []

class TestMuxs(tu.Muxs):
    async def testDone(self, status, msg=''):
        for p in procs:
            if p.returncode is None:
                try:
                    p.terminate()
                except ProcessLookupError:
                    pass
                await p.wait()
        if status:
            print(f'TEST FAILED code={status} ({msg})', file=sys.stderr, flush=True)
        else:
            print('TEST PASSED', flush=True)
        os._exit(status)


def read_log ():
    txt = ''
    for fn in sorted(os.listdir('.')):
        if fn.startswith('station.log') or fn.startswith('slave-0.log'):
            with open(fn, errors='replace') as f:
                txt += f.read()
    return txt


def profile_syncs (fn):
    with open(fn) as f:
        lines = [l for l in f if l.split('#')[0].strip()]
    return len(lines), sum('# filled' in l for l in lines)


async def run_profile (fn, raw_drift):
    for old in os.listdir('.'):
        if old.startswith('station.log') or old.startswith('slave-0.log'):
            os.remove(old)
    n, dropped_gw = profile_syncs(fn)
    env = dict(os.environ, STATION_TEST_SYNC_NOISE_FILE=fn, STATION_TEST_RAW_DRIFT_PPM=raw_drift,
               TIMESYNC_RADIO_INTV=INTV)
    station = await subprocess.create_subprocess_exec('station', '-p', '--temp', '.', env=env)
    procs.append(station)
    t0 = time.time()
    while time.time() < t0 + MAXTIME and station.returncode is None:
        await asyncio.sleep(1)
        log = read_log()
        # +1: the first sync is not logged. Stop before the profile starts over.
        if len(re.findall(r'drift sample:|Time sync rejected:', log)) + 1 >= n - 1:
            break
    exited = station.returncode
    if exited is None:
        station.terminate()
        await station.wait()
    log = read_log()
    for l in log.splitlines():
        if re.search(r'Test: |excessive clock drifts|replacing it|could not recover|Time sync qualities', l):
            print('  station: ' + l, flush=True)
    loaded = re.search(r'Test: (\d+) sync timing errors \((\d+) with quality\)', log)
    samples = len(re.findall(r'drift sample:', log))
    dropped = len(re.findall(r'Time sync rejected:', log))
    retries = [int(x) for x in re.findall(r'Repeated excessive clock drifts .* \((\d+) retries\)', log)]
    print('%s: syncs=%d samples=%d dropped=%d (gateway %d) excessive_retries=%s exited=%s'
          % (fn, n, samples, dropped, dropped_gw, retries, exited), flush=True)
    if exited is not None:
        return 'station exited (rc=%s)' % exited
    if not loaded or int(loaded.group(2)) != n:
        return 'profile not loaded with quality'
    if samples + dropped + 1 < n - 2:
        return 'only %d of %d syncs replayed' % (samples + dropped + 1, n)
    if abs(dropped - dropped_gw) > 1:
        return 'replay dropped %d syncs, the gateway %d - replay not faithful' % (dropped, dropped_gw)
    if retries and max(retries) >= 6:
        return 'excessive drifts reached %d retries' % max(retries)
    if 'could not recover' in log:
        return 'forced reset'
    return None


async def test_start():
    global muxs
    infos = tu.Infos()
    muxs = TestMuxs()
    sim = su.LgwSimServer()
    await infos.start_server()
    await muxs.start_server()
    await sim.start_server()
    problems = []
    for fn, raw_drift in PROFILES:
        p = await run_profile(fn, raw_drift)
        if p:
            problems.append('%s: %s' % (fn, p))
    await muxs.testDone(1 if problems else 0, '; '.join(problems))

tstu.setup_logging()

asyncio.ensure_future(test_start())
asyncio.get_event_loop().run_forever()
