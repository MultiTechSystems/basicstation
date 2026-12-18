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
import json
import asyncio
from asyncio import subprocess

import logging
logger = logging.getLogger('test2-ntp-slew')

import tcutils as tu
import simutils as su
import testutils as tstu

# ntpd slews CLOCK_MONOTONIC/CLOCK_REALTIME by up to 500ppm while it corrects an offset.
# A field log showed station measuring ~480ppm MCU/SX130X drift, hitting "Repeated
# excessive clock drifts" 15 times and exiting with "Clock drift could not recover,
# forcing reset" ~17s after the concentrator started - over and over while ntpd slewed.
# Station must check the drift against a clock ntpd can't slew (sys_rawTime), so it stays
# at the crystal difference (here 0) and station keeps running.
#
# STATION_TEST_NTP_SLEW_PPM makes sys_time() (CLOCK_MONOTONIC) run fast in simulator test
# builds (sys_linux.c); sys_rawTime() and the simulated concentrator stay unslewed.

SLEW_PPM = 480
RUNTIME = 60.0          # drift stats are logged every 20 radio syncs (~42s)
SLEW_TOLERANCE = 50.0   # ppm - logged system clock mean vs SLEW_PPM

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
    excessive = len(re.findall(r'Repeated excessive clock drifts', log))
    crit = 'Clock drift could not recover' in log
    means = [float(x) for x in re.findall(r'Mean MCU drift vs SX130X#0: (-?[0-9.]+)ppm', log)]
    for line in log.splitlines():
        if re.search(r'excessive clock drifts|could not recover|Mean MCU drift', line):
            print('  station: ' + line, flush=True)
    print('slew=%dppm exited=%s rc=%s excessive_warnings=%d forced_reset=%s mean_drifts=%s'
          % (SLEW_PPM, exited, station.returncode, excessive, crit, means), flush=True)
    if exited or crit:
        await muxs.testDone(1, 'station exited (rc=%s) - ntpd slew measured as clock drift' % station.returncode)
    if excessive:
        await muxs.testDone(1, '%d excessive clock drift warnings' % excessive)
    if not means:
        await muxs.testDone(1, 'no MCU drift stats logged - drift was never measured')
    # The system clock mean (used to convert MCU timespans and correct the UTC offset) must
    # show the slew: proves the slew reached station and only the raw-clock check ignores it
    if any(abs(m - SLEW_PPM) > SLEW_TOLERANCE for m in means):
        await muxs.testDone(1, 'system clock drift not ~%dppm - slew not applied?: %s' % (SLEW_PPM, means))
    await muxs.testDone(0)


async def test_start():
    global station, infos, muxs, sim
    infos = tu.Infos()
    muxs = TestMuxs()
    sim = su.LgwSimServer()
    await infos.start_server()
    await muxs.start_server()
    await sim.start_server()
    env = dict(os.environ, STATION_TEST_NTP_SLEW_PPM=str(SLEW_PPM))
    station = await subprocess.create_subprocess_exec('station', '-p', '--temp', '.', env=env)
    asyncio.ensure_future(check())

tstu.setup_logging()

asyncio.ensure_future(test_start())
asyncio.get_event_loop().run_forever()
