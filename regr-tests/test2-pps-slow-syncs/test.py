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
logger = logging.getLogger('test2-pps-slow-syncs')

import tcutils as tu
import simutils as su
import testutils as tstu

# Seen on an MTCDT (mPower 6.3.5, ARM926): the MCU/SX130X sync quality cutoff (q90 of the last 30
# measurement times) sat just above the median, dropped syncs for ~12s in a row, and station
# warned "No PPS pulse" although PPS was fine: PPS was only read from accepted syncs.
#
# STATION_TEST_SLOW_SYNCS makes the quality filter drop two runs of 10 syncs (~21s each):
#   35..44  reported 200us slow, PPS present  -> no "No PPS pulse" warning
#   61..70  reported 500us slow, PPS gone     -> the warning must still come
# The first 30 syncs set the cutoff to 100us; syncs 31..60 raise it to ~200us, so the second run
# is reported slower still to be dropped too.

SLOW = '35:10:200,61:10:500:nopps'
MAXTIME = 270.0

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


def phases (log):
    """Split the log at the first sync dropped in the PPS-lost run (quality >= 500)."""
    m = re.search(r'Time sync rejected: quality=(5\d\d|[6-9]\d\d|\d{4,}) ', log)
    return (log, '') if not m else (log[:m.start()], log[m.start():])


async def check():
    t0 = time.time()
    while time.time() < t0 + MAXTIME and station.returncode is None:
        await asyncio.sleep(2)
        p1, p2 = phases(station_log())
        # done once the PPS-lost run is over: an accepted sync after it
        if p2 and 'drift sample' in p2.split('No PPS pulse')[-1] and 'No PPS pulse' in p2:
            break
    exited = station.returncode is not None
    log = station_log()
    for l in log.splitlines():
        if re.search(r'Test: syncs|PPS|Time sync rejected|Time sync qualities|could not recover', l):
            print('  station: ' + l, flush=True)
    p1, p2 = phases(log)
    drop1 = len(re.findall(r'Time sync rejected: quality=[2-4]\d\d ', p1))
    drop2 = len(re.findall(r'Time sync rejected: quality=(5\d\d|[6-9]\d\d|\d{4,}) ', p2))
    warn1 = len(re.findall(r'No PPS pulse', p1))
    warn2 = len(re.findall(r'No PPS pulse', p2))
    print('run1 (PPS present): dropped=%d no_pps_warnings=%d   run2 (PPS gone): dropped=%d no_pps_warnings=%d  exited=%s'
          % (drop1, warn1, drop2, warn2, exited), flush=True)
    if exited:
        await muxs.testDone(1, 'station exited (rc=%s)' % station.returncode)
    if len(re.findall(r'Test: syncs \d+\.\.\d+ reported', log)) != 2:
        await muxs.testDone(1, 'slow sync ranges not loaded')
    if 'First PPS pulse acquired' not in p1:
        await muxs.testDone(1, 'no PPS acquired before the slow syncs')
    if drop1 < 8 or drop2 < 8:
        await muxs.testDone(1, 'slow syncs not dropped by the quality filter (%d, %d)' % (drop1, drop2))
    if warn1:
        await muxs.testDone(1, '"No PPS pulse" while PPS was present and only syncs were dropped')
    if not warn2:
        await muxs.testDone(1, 'no "No PPS pulse" warning when PPS was really lost')
    await muxs.testDone(0)


async def test_start():
    global station, infos, muxs, sim
    infos = tu.Infos()
    muxs = TestMuxs()
    sim = su.LgwSimServer()
    await infos.start_server()
    await muxs.start_server()
    await sim.start_server()
    env = dict(os.environ, STATION_TEST_SLOW_SYNCS=SLOW)
    station = await subprocess.create_subprocess_exec('station', '-p', '--temp', '.', env=env)
    asyncio.ensure_future(check())

tstu.setup_logging()

asyncio.ensure_future(test_start())
asyncio.get_event_loop().run_forever()
