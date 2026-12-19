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
logger = logging.getLogger('test2-sync-outlier')

import tcutils as tu
import simutils as su
import testutils as tstu

# Seen on an MTCDT (mPower 6.3.5, ARM926): after a radio start the first MCU/SX130X sync - the
# drift reference - was off by ~1.3ms, and the sync at the third retry was itself an outlier
# (9ms measurement). Replacing the reference blindly at the third retry took that outlier, and
# the following samples read -3900, -1900, -1300ppm against it: 6+ retries.
#
# sync-outlier.txt (STATION_TEST_SYNC_NOISE_FILE, us per sync): first sync +1300us, the third
# retry +4000us, the rest 0. The reference may only be replaced by a sample that agrees with the
# previous rejected one: the outlier is skipped, the reference replaced at the 5th retry, and no
# run of 6. No sample has confirmed the first sync as reference, so station only logs that at INFO
# and doesn't warn (a warning would come at 6 retries).

NOISE = 'sync-outlier.txt'
RUNTIME = 40.0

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


async def check():
    await asyncio.sleep(RUNTIME)
    exited = station.returncode is not None
    log = station_log()
    for l in log.splitlines():
        if re.search(r'drift sample|excessive clock drifts|replacing it|could not recover|Concentrator started', l):
            print('  station: ' + l, flush=True)
    loaded = re.search(r'Test: (\d+) sync timing errors', log)
    retries = [int(x) for x in re.findall(r'Repeated excessive clock drifts .* \((\d+) retries\)', log)]
    unconfirmed = len(re.findall(r'excessive drifts against an unconfirmed reference', log))
    replaced = len(re.findall(r'but not with the drift reference - replacing it', log))
    samples = len(re.findall(r'drift sample:', log))
    print('samples=%d excessive_retries=%s unconfirmed=%d replaced=%d exited=%s'
          % (samples, retries, unconfirmed, replaced, exited), flush=True)
    if exited:
        await muxs.testDone(1, 'station exited (rc=%s)' % station.returncode)
    if not loaded:
        await muxs.testDone(1, 'sync error sequence not loaded')
    if samples < 12:
        await muxs.testDone(1, 'only %d drift samples' % samples)
    if retries:
        await muxs.testDone(1, 'excessive drift warning at %s retries - a bad first sync is not worth a warning' % retries)
    if not unconfirmed:
        await muxs.testDone(1, 'no excessive drifts against the first sync logged - bad first sync not applied?')
    if replaced != 1:
        await muxs.testDone(1, 'drift reference replaced %d times, expected once' % replaced)
    await muxs.testDone(0)


async def test_start():
    global station, infos, muxs, sim
    infos = tu.Infos()
    muxs = TestMuxs()
    sim = su.LgwSimServer()
    await infos.start_server()
    await muxs.start_server()
    await sim.start_server()
    env = dict(os.environ, STATION_TEST_SYNC_NOISE_FILE=NOISE)
    station = await subprocess.create_subprocess_exec('station', '-p', '--temp', '.', env=env)
    asyncio.ensure_future(check())

tstu.setup_logging()

asyncio.ensure_future(test_start())
asyncio.get_event_loop().run_forever()
