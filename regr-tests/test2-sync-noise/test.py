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
import asyncio
from asyncio import subprocess

import logging
logger = logging.getLogger('test2-sync-noise')

import tcutils as tu
import simutils as su
import testutils as tstu

# Replays 300 MCU/SX130X time syncs recorded on an MTCAP3 (mPower 6.3.5, soak of
# 2026-12-18) through the simulator: STATION_TEST_SYNC_NOISE_FILE gives each sync its recorded
# timing error and measurement time (sync-noise-mtcap3-x5.txt, made with profileexport.py), and
# STATION_TEST_RAW_DRIFT_PPM the -20ppm oscillator offset those gateways measure. Recorded at a
# 2.1s sync interval, replayed at 420ms with the errors scaled by 1/5 (same ppm).
#
# The excessive-drift threshold was the q90 of |drift|, so ~10% of healthy samples exceeded it and
# runs of three logged "Repeated excessive clock drifts" 3-6 times an hour on these gateways (2 on
# this stretch; replaying the whole 2.9h trace gave the 16 warnings the gateway logged). Excessive
# now means deviating from the recent median by more than 150% of the q90 deviation: no warnings,
# and the drift check must still see the recorded noise (enough drift samples, drift statistics
# adapting below 100ppm).

NOISE = 'sync-noise-mtcap3-x5.txt'
MAXTIME = 200.0         # 300 syncs at 420ms take ~130s, plus the concentrator start

station = None
infos = None
muxs = None
sim = None

class TestMuxs(tu.Muxs):
    async def testDone(self, status, msg=''):
        global station
        if station:
            try:
                station.terminate()
            except ProcessLookupError:
                pass
            await station.wait()
            station = None
        if status:
            print(f'TEST FAILED code={status} ({msg})', file=sys.stderr, flush=True)
        else:
            print('TEST PASSED', flush=True)
        os._exit(status)


def station_log ():
    txt = ''
    for fn in sorted(os.listdir('.')):
        if fn.startswith('station.log') or fn.startswith('slave-0.log'):
            with open(fn, errors='replace') as f:
                txt += f.read()
    return txt


def profile_syncs (fn):
    with open(fn) as f:
        return sum(1 for l in f if l.split('#')[0].strip())


async def check():
    n = profile_syncs(NOISE)
    t0 = asyncio.get_event_loop().time()
    while asyncio.get_event_loop().time() < t0 + MAXTIME and station.returncode is None:
        await asyncio.sleep(1)
        # +1: the first sync is not logged. Stop before the profile starts over.
        if len(re.findall(r'drift sample:|Time sync rejected:', station_log())) + 1 >= n - 1:
            break
    exited = station.returncode is not None
    log = station_log()
    loaded = re.search(r'Test: (\d+) sync timing errors \((\d+) with quality\)', log)
    samples = re.findall(r'drift sample: ([-+][\d.]+)ppm', log)
    thres = [float(x) for x in re.findall(r'MCU/SX130X drift stats: .* threshold q90: [-+]?([\d.]+)ppm', log)]
    warns = [l for l in log.splitlines() if re.search(r'excessive clock drifts|could not recover', l)]
    for l in warns:
        print('  station: ' + l, flush=True)
    print('noise=%s samples=%d thresholds=%s warnings=%d exited=%s'
          % (loaded and loaded.group(1), len(samples), thres, len(warns), exited), flush=True)
    # margin: a warning takes 3 excessive samples in a row - how close did it get?
    exc = [int(x) for x in re.findall(r'drift sample: .* excessive=(\d+)', log)]
    print('longest run of excessive samples: %d (a warning takes 3)' % max(exc or [0]), flush=True)
    if exited:
        await muxs.testDone(1, 'station exited (rc=%s)' % station.returncode)
    if not loaded or int(loaded.group(2)) != int(loaded.group(1)):
        await muxs.testDone(1, 'recorded sync profile not loaded with measurement times')
    if len(samples) < 250:
        await muxs.testDone(1, 'only %d drift samples - sync interval not 420ms?' % len(samples))
    if not thres or min(thres) >= 100.0:
        await muxs.testDone(1, 'drift threshold never adapted - noise not applied?')
    if warns:
        await muxs.testDone(1, '%d excessive drift warnings on recorded MTCAP3 noise' % len(warns))
    await muxs.testDone(0)


async def test_start():
    global station, infos, muxs, sim
    infos = tu.Infos()
    muxs = TestMuxs()
    sim = su.LgwSimServer()
    await infos.start_server()
    await muxs.start_server()
    await sim.start_server()
    env = dict(os.environ,
               STATION_TEST_SYNC_NOISE_FILE=NOISE,
               STATION_TEST_RAW_DRIFT_PPM='-20',
               TIMESYNC_RADIO_INTV='"420ms"')
    station = await subprocess.create_subprocess_exec('station', '-p', '--temp', '.', env=env)
    asyncio.ensure_future(check())

tstu.setup_logging()

asyncio.ensure_future(test_start())
asyncio.get_event_loop().run_forever()
