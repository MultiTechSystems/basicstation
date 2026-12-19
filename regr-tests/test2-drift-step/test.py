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
logger = logging.getLogger('test2-drift-step')

import tcutils as tu
import simutils as su
import testutils as tstu

# The MCU/SX130X oscillator drift changes, e.g. with temperature (STATION_TEST_RAW_DRIFT_STEP):
# from -20ppm (as measured on MTCAP3) to
#   +60ppm   within MAX_MCU_DRIFT_THRES (100ppm): station must follow - no "Repeated excessive clock
#            drifts" warning, no reset, the new drift accepted. With the old threshold (q90 of
#            |drift|, also at 150%) every sample after the step was excessive until the 6th retry
#            reset the threshold: 2 warnings.
#   +150ppm  beyond it: must still end in "Clock drift could not recover, forcing reset". After the
#            step the drift reference was confirmed by good samples: the first warning comes at
#            3 retries. With the drift already there when the radio starts, no sample confirms the
#            first sync as reference: the first warning comes at 6 retries (a bad first sync is
#            replaced before that), the reset as before.
# Noise-free, at a 420ms sync interval: the step comes after 15s, when 20+ samples are in.

INTV = '"420ms"'
STEP_AFTER = 15
RUNS = [
    # step to ppm, after s, run for s, expect forced reset, retries at the first warning
    (60,  STEP_AFTER, 40.0, False, None),
    (150, STEP_AFTER, 40.0, True,  3),
    (150, 0,          40.0, True,  6),
]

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


async def run_step (ppm, after, runtime, expect_reset, first_warn):
    for old in os.listdir('.'):
        if old.startswith('station.log') or old.startswith('slave-0.log'):
            os.remove(old)
    env = dict(os.environ, STATION_TEST_RAW_DRIFT_PPM='-20',
               STATION_TEST_RAW_DRIFT_STEP='%d:%d' % (after, ppm), TIMESYNC_RADIO_INTV=INTV)
    station = await subprocess.create_subprocess_exec('station', '-p', '--temp', '.', env=env)
    procs.append(station)
    t0 = time.time()
    while time.time() < t0 + runtime and station.returncode is None:
        await asyncio.sleep(1)
    exited = station.returncode
    if exited is None:
        station.terminate()
        await station.wait()
    log = read_log()
    for l in log.splitlines():
        if re.search(r'Test: raw MCU drift|excessive clock drifts|replacing it|could not recover', l):
            print('  station: ' + l, flush=True)
    step = re.search(r'Test: raw MCU drift', log)
    drifts = [float(x) for x in re.findall(r'drift sample: ([-+][\d.]+)ppm', log)]
    retries = [int(x) for x in re.findall(r'Repeated excessive clock drifts .* \((\d+) retries\)', log)]
    reset = 'could not recover' in log
    print('step -20 -> %+dppm after %ds: samples=%d last drifts=%s excessive_retries=%s forced_reset=%s exited=%s'
          % (ppm, after, len(drifts), drifts[-3:], retries, reset, exited), flush=True)
    if not step:
        return 'drift step not set up'
    if expect_reset:
        if not reset:
            return 'no forced reset - a drift beyond MAX_MCU_DRIFT_THRES went undetected'
        if not retries or retries[0] != first_warn:
            return 'first excessive drift warning at %s retries, expected %d' % (retries[:1] or None, first_warn)
        return None
    if exited is not None:
        return 'station exited (rc=%s)' % exited
    if retries:
        return '%d excessive drift warnings after a drift change within limits' % len(retries)
    if not drifts or abs(drifts[-1] - ppm) > 5:
        return 'new drift not accepted (last sample %s)' % (drifts[-1:] or None)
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
    for ppm, after, runtime, expect_reset, first_warn in RUNS:
        p = await run_step(ppm, after, runtime, expect_reset, first_warn)
        if p:
            problems.append('%+dppm after %ds: %s' % (ppm, after, p))
    await muxs.testDone(1 if problems else 0, '; '.join(problems))

tstu.setup_logging()

asyncio.ensure_future(test_start())
asyncio.get_event_loop().run_forever()
