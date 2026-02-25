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

from typing import Any,Dict,List,Tuple,Union
import os
import sys
import asyncio
import socket
import struct
import time
import logging

logger = logging.getLogger('simutils')

class LgwHAL():
    BW_500KHZ = 0x01
    BW_250KHZ = 0x02
    BW_125KHZ = 0x03

    BW_MAP = {
        125: BW_125KHZ,
        250: BW_250KHZ,
        500: BW_500KHZ,
    }

    DR_LORA_SF5  = 0x05  # SX1302/SX1303 only
    DR_LORA_SF6  = 0x06  # SX1302/SX1303 only
    DR_LORA_SF7  = 0x02
    DR_LORA_SF8  = 0x04
    DR_LORA_SF9  = 0x08
    DR_LORA_SF10 = 0x10
    DR_LORA_SF11 = 0x20
    DR_LORA_SF12 = 0x40

    DR_MAP = {
        5:  DR_LORA_SF5 ,  # SX1302/SX1303 only
        6:  DR_LORA_SF6 ,  # SX1302/SX1303 only
        7:  DR_LORA_SF7 ,
        8:  DR_LORA_SF8 ,
        9:  DR_LORA_SF9 ,
        10: DR_LORA_SF10,
        11: DR_LORA_SF11,
        12: DR_LORA_SF12,
    }

    CR_LORA_4_5 = 0x01
    CR_LORA_4_6 = 0x02
    CR_LORA_4_7 = 0x03
    CR_LORA_4_8 = 0x04

    @classmethod
    def add_rps(cls, pkt, rps):
        pkt['bandwidth'] = cls.BW_MAP[rps[1]]
        pkt['datarate'] = cls.DR_MAP[rps[0]]

class Lgw1(LgwHAL):
    SIZE_PKT_TX = 288
    SIZE_PKT_RX = 300
    OFF_PKT_RX_PAYLOAD = 44
    OFF_PKT_TX_PAYLOAD = 30
    STAT_CRC_OK = 0x10
    MOD_LORA = 0x10
    MOD_FSK  = 0x20
    IMMEDIATE = 0
    TIMESTAMPED = 1
    ON_GPS = 2

    @classmethod
    def pack_pkt_rx (cls, pkt:Dict[str,Any], xticks):
        count_us = xticks & 0xFFFFFFFF
        p = pkt.get('payload',b'')
        f = (
        pkt.get('freq_hz'   ,           0), # central frequency of the IF chain */
        pkt.get('if_chain'  ,           0), # by which IF chain was packet received */
        pkt.get('status'    , cls.STAT_CRC_OK), # status of the received packet */
        pkt.get('count_us'  ,    count_us), # internal concentrator counter for timestamping, 1 microsecond resolution */
        pkt.get('rf_chain'  ,           0), # through which RF chain the packet was received */
        pkt.get('modulation',    cls.MOD_LORA), # modulation used by the packet */
        pkt.get('bandwidth' ,   cls.BW_125KHZ), # modulation bandwidth (LoRa only) */
        pkt.get('datarate'  , cls.DR_LORA_SF7), # RX datarate of the packet (SF for LoRa) */
        pkt.get('coderate'  , cls.CR_LORA_4_5), # error-correcting code of the packet (LoRa only) */
        pkt.get('rssi'      ,       -50.0), # average packet RSSI in dB */
        pkt.get('snr'       ,         9.0), # average packet SNR, in dB (LoRa only) */
        pkt.get('snr_min'   ,         8.7), # minimum packet SNR, in dB (LoRa only) */
        pkt.get('snr_max'   ,         9.3), # maximum packet SNR, in dB (LoRa only) */
        pkt.get('crc'       ,           0), # CRC that was received in the payload */
        pkt.get('size'      ,      len(p)), # payload size in bytes */
        )
        data = struct.pack("@IBBIBBBIBffffHH", *f)
        return data + p + b'\x00' * (cls.SIZE_PKT_RX-cls.OFF_PKT_RX_PAYLOAD-len(p))

    @classmethod
    def unpack_pkt_tx (cls, data):
        assert len(data) == cls.SIZE_PKT_TX
        fields = \
        ('freq_hz'   , # central frequency of the IF chain */
        'tx_mode'   , # select on what event/time the TX is triggered */
        'count_us'  , # internal concentrator counter for timestamping, 1 microsecond resolution */
        'rf_chain'  , # through which RF chain the packet was received */
        'rf_power'  , # TX power, in dBm */
        'modulation', # modulation used by the packet */
        'bandwidth' , # modulation bandwidth (LoRa only) */
        'datarate'  , # RX datarate of the packet (SF for LoRa) */
        'coderate'  , # error-correcting code of the packet (LoRa only) */
        'invert_pol', # invert signal polarity, for orthogonal downlinks (LoRa only) */
        'f_dev'     , # frequency deviation, in kHz (FSK only) */
        'preamble'  , # set the preamble length, 0 for default */
        'no_crc'    , # if true, do not send a CRC in the packet */
        'no_header' , # if true, enable implicit header mode (LoRa), fixed length (FSK) */
        'size'        # payload size in bytes */
        )
        elems = struct.unpack_from("@IBIBbBBIBBBHBBH", data, 0)
        pkt = dict(zip(fields, elems))
        pkt['payload'] = data[cls.OFF_PKT_TX_PAYLOAD:cls.OFF_PKT_TX_PAYLOAD+pkt['size']]
        return pkt

class Lgw1302(LgwHAL):
    """SX1302/SX1303 HAL - plain integer SF/BW values, different struct layout."""
    SIZE_PKT_TX = 292
    SIZE_PKT_RX = 316
    OFF_PKT_RX_PAYLOAD = 52
    OFF_PKT_TX_PAYLOAD = 34
    STAT_CRC_OK = 0x10
    MOD_LORA = 0x10
    MOD_FSK  = 0x20
    IMMEDIATE = 0
    TIMESTAMPED = 1
    ON_GPS = 2

    BW_500KHZ = 0x06
    BW_250KHZ = 0x05
    BW_125KHZ = 0x04

    BW_MAP = {
        125: 0x04,
        250: 0x05,
        500: 0x06,
    }

    DR_LORA_SF5  = 5
    DR_LORA_SF6  = 6
    DR_LORA_SF7  = 7
    DR_LORA_SF8  = 8
    DR_LORA_SF9  = 9
    DR_LORA_SF10 = 10
    DR_LORA_SF11 = 11
    DR_LORA_SF12 = 12

    DR_MAP = {
        5:  5,
        6:  6,
        7:  7,
        8:  8,
        9:  9,
        10: 10,
        11: 11,
        12: 12,
    }

    @classmethod
    def pack_pkt_rx (cls, pkt:Dict[str,Any], xticks):
        count_us = xticks & 0xFFFFFFFF
        p = pkt.get('payload',b'')
        # SX1302 struct lgw_pkt_rx_s layout (offsets from C compiler):
        #   0: freq_hz(u32) 4: freq_offset(i32) 8: if_chain(u8) 9: status(u8)
        #  12: count_us(u32) 16: rf_chain(u8) 17: modem_id(u8) 18: modulation(u8)
        #  19: bandwidth(u8) 20: datarate(u32) 24: coderate(u8)
        #  28: rssic(f32) 32: rssis(f32) 36: snr(f32) 40: snr_min(f32) 44: snr_max(f32)
        #  48: crc(u16) 50: size(u16) 52: payload[256]
        # 308: ftime_received(bool/u8) 312: ftime(u32)
        f = (
        pkt.get('freq_hz'   ,           0),
        pkt.get('freq_offset',          0),
        pkt.get('if_chain'  ,           0),
        pkt.get('status'    , cls.STAT_CRC_OK),
        pkt.get('count_us'  ,    count_us),
        pkt.get('rf_chain'  ,           0),
        pkt.get('modem_id'  ,           0),
        pkt.get('modulation',    cls.MOD_LORA),
        pkt.get('bandwidth' ,   cls.BW_125KHZ),
        pkt.get('datarate'  , cls.DR_LORA_SF7),
        pkt.get('coderate'  , cls.CR_LORA_4_5),
        pkt.get('rssic'     ,       -50.0),
        pkt.get('rssis'     ,       -50.0),
        pkt.get('snr'       ,         9.0),
        pkt.get('snr_min'   ,         8.7),
        pkt.get('snr_max'   ,         9.3),
        pkt.get('crc'       ,           0),
        pkt.get('size'      ,      len(p)),
        )
        # Pack header: Ii BB I BB BB I B xxx fff ff HH
        data = struct.pack("@IiBB2xIBBBBIB3xfffffHH", *f)
        assert len(data) == cls.OFF_PKT_RX_PAYLOAD
        data += p + b'\x00' * (256 - len(p))
        # ftime_received(bool at 308) + padding + ftime(u32 at 312)
        data += struct.pack("@B3xI", 0, 0)
        assert len(data) == cls.SIZE_PKT_RX
        return data

    @classmethod
    def unpack_pkt_tx (cls, data):
        assert len(data) == cls.SIZE_PKT_TX
        # SX1302 struct lgw_pkt_tx_s layout:
        #  0: freq_hz(u32)  4: tx_mode(u8)  8: count_us(u32)  12: rf_chain(u8)
        # 13: rf_power(i8) 14: modulation(u8) 15: freq_offset(i8) 16: bandwidth(u8)
        # 20: datarate(u32) 24: coderate(u8) 25: invert_pol(bool) 26: f_dev(u8)
        # 28: preamble(u16) 30: no_crc(bool) 31: no_header(bool) 32: size(u16)
        # 34: payload[256]
        fields = (
        'freq_hz'   ,
        'tx_mode'   ,
        'count_us'  ,
        'rf_chain'  ,
        'rf_power'  ,
        'modulation',
        'freq_offset',
        'bandwidth' ,
        'datarate'  ,
        'coderate'  ,
        'invert_pol',
        'f_dev'     ,
        'preamble'  ,
        'no_crc'    ,
        'no_header' ,
        'size'      ,
        )
        elems = struct.unpack_from("@IB3xIBbBbB3xIBBB1xHBBH", data, 0)
        pkt = dict(zip(fields, elems))
        pkt['payload'] = data[cls.OFF_PKT_TX_PAYLOAD:cls.OFF_PKT_TX_PAYLOAD+pkt['size']]
        return pkt

MAX_CCA_INFOS  = 10  # keep in sync with lgwsim.c
MAGIC_CCA_FREQ = 0xCCAFCCAF  # ditto

class FrmType(object):
    JREQ = 0x00
    JACC = 0x20
    DAUP = 0x40  # data (unconfirmed) up
    DADN = 0x60  # data (unconfirmed) dn
    DCUP = 0x80  # data confirmed up
    DCDN = 0xA0  # data confirmed dn
    REJN = 0xC0  # rejoin for roaming
    PROP = 0xE0


def makeDF(mhdr=FrmType.DAUP, fctrl=0, fcnt=0, devaddr=1, fopts=b'', port=-1, payload=b'', mic=1):
    b = struct.pack('<BiBH', mhdr, devaddr, fctrl|len(fopts), fcnt) + fopts
    if port >= 0:
        b += struct.pack('B', port) + payload
    b += struct.pack('<i', mic)
    return b


class LgwSimServer:
    def __init__(self, path:str='spidev') -> None:
        self.path = path
        self.units = {}

    async def start_server(self):
        logger.debug('  LgwSimServer starting...')
        if os.path.exists(self.path):
            os.unlink(self.path)   # avoid "address already in use" if file exists
        self.sock = await asyncio.start_unix_server(self.connected, self.path)

    def close(self):
        for lgwsim in self.units.values():
            lgwsim.close()
        self.units = {}

    async def connected(self, reader, writer) -> None:
        # Detect HAL type from handshake packet size:
        #   SX1301 lgwsim.c     writes sizeof(lgw_pkt_tx_s) = 288 bytes
        #   SX1302 lgwsim1302.c writes sizeof(lgw_pkt_tx_s) = 292 bytes
        # Read common prefix, then try to read 4 more bytes with a short timeout
        p = await reader.readexactly(Lgw1.SIZE_PKT_TX)
        extra_len = Lgw1302.SIZE_PKT_TX - Lgw1.SIZE_PKT_TX
        try:
            extra = await asyncio.wait_for(reader.readexactly(extra_len), timeout=0.5)
            p = p + extra
            hal = Lgw1302
            pkt = Lgw1302.unpack_pkt_tx(p)
            logger.debug('  LGWSIM: Detected SX1302 HAL (pkt size=%d)', len(p))
        except (asyncio.TimeoutError, asyncio.IncompleteReadError):
            hal = Lgw1
            pkt = Lgw1.unpack_pkt_tx(p)
            logger.debug('  LGWSIM: Detected SX1301 HAL (pkt size=%d)', len(p))
        timeOffset = (pkt['freq_hz']<<32) + pkt['count_us']
        # Handle signed 64-bit timeOffset (negative when station starts early in VM lifecycle)
        if timeOffset >= (1 << 63):
            timeOffset -= (1 << 64)
        unitIdx = pkt['f_dev']
        lgwsim = self.make_lgwsim(unitIdx, hal, timeOffset, reader, writer)
        logger.debug('  LgwSimServer: SPI device #%d connected (timeOffset=0x%X xticksNow=0x%X)' % (unitIdx, timeOffset, lgwsim.xticks()))
        self.units[unitIdx] = lgwsim
        await self.on_connected(lgwsim)

    def make_lgwsim(self, unitIdx, hal, timeOffset, reader, writer) -> 'LgwSim':
        return LgwSim(self, unitIdx, hal, timeOffset, reader, writer)

    async def on_connected(self, lgwsim:'LgwSim') -> None:
        await lgwsim.on_connected()

    async def on_tx(self, lgwsim, pkt):
        pass


class LgwSim:
    def __init__(self, server, unitIdx:int, hal:Union[Lgw1,Lgw1302], timeOffset:int, reader:asyncio.StreamReader, writer:asyncio.StreamWriter) -> None:
        self.unitIdx = unitIdx
        self.server = server
        self.hal = hal
        self.reader = reader
        self.writer = writer
        self.timeOffset = timeOffset # This assumes target to run on the same system clock as simulation
        self.read_task = asyncio.ensure_future(self.read_loop())

    def xticks(self) -> int:
        return int(time.monotonic()*1e6) - self.timeOffset

    def xticks2mono(self, xticks:int) -> int:
        return self.timeOffset + xticks

    def mono2xticks(self, mono:int) -> int:
        return mono - self.timeOffset

    def close(self):
        self.writer.close()
        self.writer = None
        self.read = None

    async def read_loop(self):
        try:
            while True:
                p = await self.reader.readexactly(self.hal.SIZE_PKT_TX)
                pkt = self.hal.unpack_pkt_tx(p)
                await self.on_tx(pkt)
        except (BrokenPipeError, ConnectionResetError, asyncio.IncompleteReadError):
            pass
        except Exception as exc:
            logger.error('  LGWSIM(%d): Exception: %s', self.unitIdx, exc, exc_info=True)
        logger.debug('  LGWSIM(%d): Closing.', self.unitIdx)
        await self.server.on_close()
        self.server.units.pop(self.unitIdx,None)

    async def send_rx(self, rps:Tuple[int,int], freq=869.515, rxtime=None, frame=b''):
        pkt = {
            'freq_hz': int(freq*1e6),
            'payload': frame
        }
        self.hal.add_rps(pkt, rps)
        p = self.hal.pack_pkt_rx(pkt, rxtime or self.xticks())
        self.writer.write(p)
        await self.writer.drain()

    async def send_cca(self, cca_infos:List[Tuple[int,int,int]]):
        assert len(cca_infos) < MAX_CCA_INFOS
        cca_infos = cca_infos + [(0,0,0)] * (MAX_CCA_INFOS - len(cca_infos))
        p = (struct.pack("@II", MAGIC_CCA_FREQ, 0) +
             b''.join(struct.pack("@IQQ", int(i[0]*1e6), i[1], i[2])
                      for i in cca_infos))
        p += b'\x00' * (self.hal.SIZE_PKT_RX - len(p))
        self.writer.write(p)
        await self.writer.drain()

    async def on_connected(self) -> None:
        pass

    async def on_tx(self, pkt):
        await self.server.on_tx(self, pkt)

    async def on_close(self):
        pass


class LgwSimLoopbackSetup:
    def __init__(self) -> None:
        self.router_side = LgwSimServer('spidev.router')
        self.device_side = LgwSimServer('spidev.device')

    async def close(self) -> None:
        self.router_side.close()
        self.router_side = None
        self.device_side.close()
        self.device_side = None

    async def forward(self, src_side, dst_side, src_lgwsim, pkt):
        unitIdx = src_lgwsim.unitIdx
        if unitIdx not in dst_side.units:
            logger.error('Unit %d of %s not yet connected - dropping TX frame', unitIdx, dst_side.path)
            return
        dst_lgwsim = dst_side.units[unitIdx]
        xticks = dst_side.mono2xticks(src_side.xticks2mono(pkt['count_us']))
        dst_lgwsim.writer.write(pack_pkt_rx(pkt, xticks))
        await dst_lgwsim.writer.drain()


    async def on_connected_router(self, lgwsim:'LgwSim') -> None:
        await lgwsim.on_connected()
        lgwsim.on_close = self.close
        lgwsim.on_tx = lambda lgwsim, pkt: self.forward(self.router_side, self.device_side, lgwsim, pkt)


    async def start(self) -> None:
        await self.router_side.start_server()
        await self.device_side.start_server()
