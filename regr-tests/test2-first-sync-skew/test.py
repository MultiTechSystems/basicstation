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
logger = logging.getLogger('test2-first-sync-skew')

import tcutils as tu
import simutils as su
import testutils as tstu

# On MTCAP3 the first MCU/SX130X time sync after the concentrator starts can take several ms
# (seen: 4-9ms vs ~0.4ms normally), so its midpoint is off by ~2ms. That sample became the drift
# reference; every later sample then showed a drift of 2ms/elapsed (-450ppm falling as 1/t),
# was rejected as excessive while the bad reference was kept, and after 15 retries (~17s)
# station logged "Clock drift could not recover, forcing reset" and exited. Seen after a radio
# restart caused by an LNS reconnect.
#
# STATION_TEST_FIRST_SYNC_SKEW_US delays the counter read of each radio session's first sync
# in simulator test builds (ral_lgw.c). Station must replace the bad reference after a few
# excessive drifts and keep running. No sample confirmed the first sync, so the excessive drifts
# are logged at INFO and must not end in a warning.

SKEW_US = 4000
RUNTIME = 30.0          # the forced reset came ~17s after the concentrator started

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
                pass    # station already exited - still report the result below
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
    retries = [int(x) for x in re.findall(r'Repeated excessive clock drifts .* \((\d+) retries\)', log)]
    unconfirmed = len(re.findall(r'excessive drifts against an unconfirmed reference', log))
    replaced = len(re.findall(r'drift reference - replacing it', log))
    crit = 'Clock drift could not recover' in log
    for line in log.splitlines():
        if re.search(r'excessive clock drifts|unconfirmed reference|replacing it|could not recover|Concentrator started', line):
            print('  station: ' + line, flush=True)
    print('skew=%dus exited=%s rc=%s excessive_retries=%s unconfirmed=%d replaced=%d forced_reset=%s'
          % (SKEW_US, exited, station.returncode, retries, unconfirmed, replaced, crit), flush=True)
    if exited or crit:
        await muxs.testDone(1, 'station exited (rc=%s) - kept a bad first sync as drift reference' % station.returncode)
    if retries:
        await muxs.testDone(1, 'excessive drift warning at %s retries - a bad first sync is not worth a warning' % retries)
    if not unconfirmed:
        await muxs.testDone(1, 'no excessive drifts against the first sync logged - skewed first sync not applied?')
    if not replaced:
        await muxs.testDone(1, 'bad first sync not replaced as drift reference')
    await muxs.testDone(0)


async def test_start():
    global station, infos, muxs, sim
    infos = tu.Infos()
    muxs = TestMuxs()
    sim = su.LgwSimServer()
    await infos.start_server()
    await muxs.start_server()
    await sim.start_server()
    env = dict(os.environ, STATION_TEST_FIRST_SYNC_SKEW_US=str(SKEW_US))
    station = await subprocess.create_subprocess_exec('station', '-p', '--temp', '.', env=env)
    asyncio.ensure_future(check())

tstu.setup_logging()

asyncio.ensure_future(test_start())
asyncio.get_event_loop().run_forever()
