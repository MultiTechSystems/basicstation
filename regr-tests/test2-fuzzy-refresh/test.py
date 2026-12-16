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
import sys
import time
import json
import asyncio
from asyncio import subprocess

import logging
logger = logging.getLogger('test2-fuzzy-refresh')

import tcutils as tu
import simutils as su
import testutils as tstu

# Fuzzy PPS mode: the LNS round trip is the only GPS time reference, and GPS time
# conversions reject it after PPS_VALID_INTV. Station must keep re-syncing on its own:
# after the initial volley, one request every TIMESYNC_FUZZY_REFRESH (6s here).

REFRESH = 6.0
RUNTIME = 32.0

station = None
infos = None
muxs = None
sim = None

class TestMuxs(tu.Muxs):
    reqs = []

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

    async def handle_timesync(self, ws, msg):
        self.reqs.append(time.time())
        await super().handle_timesync(ws, msg)


async def check():
    await asyncio.sleep(RUNTIME)
    r = muxs.reqs
    if not r:
        await muxs.testDone(1, 'no timesync requests')
    # Group requests separated by less than 2s (a volley or a retry) into rounds
    rounds = [[r[0]]]
    for t in r[1:]:
        if t - rounds[-1][-1] < 2.0:
            rounds[-1].append(t)
        else:
            rounds.append([t])
    gaps = [b[0]-a[0] for a,b in zip(rounds, rounds[1:])]
    print('timesync requests=%d rounds=%d sizes=%s gaps=%s' % (len(r), len(rounds), [len(x) for x in rounds], ['%.1f' % g for g in gaps]), flush=True)
    if len(rounds) < 3:
        await muxs.testDone(1, 'station stopped re-syncing after the first sync (%d rounds)' % len(rounds))
    if any(g < REFRESH-1 or g > REFRESH+TIMESYNC_SLACK for g in gaps):
        await muxs.testDone(1, 'refresh gaps outside %.0f..%.0fs: %s' % (REFRESH-1, REFRESH+TIMESYNC_SLACK, gaps))
    if any(len(x) > 1 for x in rounds[1:]):
        await muxs.testDone(1, 'refresh sent a burst instead of one request: %s' % [len(x) for x in rounds])
    await muxs.testDone(0)

# Timer checks every TIMESYNC_LNS_PAUSE (5s), so a refresh starts up to 5s late
TIMESYNC_SLACK = 5.5

async def test_start():
    global station, infos, muxs, sim
    infos = tu.Infos()
    muxs = TestMuxs()
    sim = su.LgwSimServer()
    await infos.start_server()
    await muxs.start_server()
    await sim.start_server()
    station = await subprocess.create_subprocess_exec('station', '-p', '--temp', '.')
    asyncio.ensure_future(check())

tstu.setup_logging()

asyncio.ensure_future(test_start())
asyncio.get_event_loop().run_forever()
