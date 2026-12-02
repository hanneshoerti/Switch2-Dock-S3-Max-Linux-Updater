#!/usr/bin/env python3
"""
Tests gegen einen simulierten CH7218 (kein Gerät nötig).

    python3 tests/test_simulator.py

Der Simulator bildet die Register-Schnittstelle nach, wie sie das Original-Tool
benutzt: SPI-Befehlspuffer 0x0520 / Trigger 0x052B / Daten 0x0510 (FLASH-Typ)
und Seitenzugriff über 0x0738 / 0x0705 (EEPRAM-Typ).
"""
import argparse
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import ch7218_update as T  # noqa: E402

T.sleep_us = lambda us: None
T.PROGRESS = lambda *a: None
T.log = lambda m="": None


class FakeCH7218:
    def __init__(self, flash, eepram=False, clock=3, faults=0, wip_polls=2):
        self.regs = bytearray(0x10000)
        self.flash = bytearray(flash)
        self.regs[0x5002], self.regs[0x5003] = 0x99, 84
        self.regs[0x0307] = 1 if eepram else 0
        self.regs[0x0403] = clock << 6
        self.wel = False
        self.wip = 0
        self.wip_polls = wip_polls
        self.faults = faults
        self.erases = []
        self.ee_addr = 0

    def ctrl_transfer(self, rt, req, val, idx, data, timeout):
        if rt == 0x40:
            assert req == 0xA0 and val == 0
            data = bytes(data)
            self.regs[idx:idx + len(data)] = data
            if idx == 0x52B and len(data) == 1:
                self._spi(data[0])
            if idx == 0x738:
                self._ee(data)
            return len(data)
        assert rt == 0xC0 and req == 0xB0 and val == 0
        return bytes(self.regs[idx:idx + data])

    def _spi(self, go):
        r = self.regs
        op = r[0x520]
        a = r[0x521] << 16 | r[0x522] << 8 | r[0x523]
        if op == 0x05:
            if self.wip:
                self.wip -= 1
            r[0x510] = (self.wel << 1) | (1 if self.wip else 0)
        elif op == 0x06:
            self.wel = True
        elif op in (0x20, 0x52, 0xD8):
            assert self.wel, "Erase ohne WREN"
            size = {0x20: 0x1000, 0x52: 0x8000, 0xD8: 0x10000}[op]
            assert a % size == 0
            self.flash[a:a + size] = b"\xff" * size
            self.erases.append((op, a))
            self.wel = False
            self.wip = self.wip_polls
        elif op == 0x02:
            assert go == 2 and self.wel, "Page-Program ohne WREN"
            d = bytes(r[0x530:0x540])
            if self.faults and a == 0x1230:
                self.faults -= 1
                d = b"\x00" * 16
            for i in range(16):
                self.flash[a + i] &= d[i]
            self.wel = False
        elif op == 0x0B:
            assert go == 4
            r[0x510:0x520] = self.flash[a:a + 16]
        elif op == 0x01:
            self.wel = False
        else:
            raise AssertionError(f"unbekannter SPI-Befehl {op:02x}")

    def _ee(self, d):
        if d[0] == 0xA6 and len(d) == 0x23:
            a = d[1] << 8 | d[2]
            self.flash[a:a + 32] = d[3:]
        elif d[0] == 0xA6 and len(d) == 3:
            self.ee_addr = d[1] << 8 | d[2]
        elif d[0] == 0xA7 and len(d) == 1:
            self.regs[0x705:0x725] = self.flash[self.ee_addr:self.ee_addr + 32]


def make_keys(buf, seed=1):
    rnd = random.Random(seed)
    for i in range(0xF200, 0xF2FE):
        buf[i] = rnd.randrange(256)
    s = sum(buf[0xF200:0xF2FE]) & 0xFFFF
    buf[0xF2FE], buf[0xF2FF] = s & 255, s >> 8
    for i in range(0xF800, 0xFF3C):
        buf[i] = rnd.randrange(256)
    s = sum(buf[0xF800:0xFF3C]) & 0xFFFF
    buf[0xFF3C], buf[0xFF3D] = s & 255, s >> 8
    for i in range(0xFFCA, 0xFFD2):
        buf[i] = rnd.randrange(20)
    buf[0xFFD2] = (sum(buf[0xFFCA:0xFFD2]) & 255) + 1
    for i in range(0xFFD3, 0xFFDB):
        buf[i] = rnd.randrange(20)
    buf[0xFFDB] = (sum(buf[0xFFD3:0xFFDB]) & 255) + 1


def set_header(buf, clockbyte):
    buf[0xFFE0] = clockbyte
    for i in range(0xFFE1, 0xFFFE):
        buf[i] = (i * 7) & 0xFF
    s = sum(buf[0xFFE0:0xFFFE]) & 0xFFFF
    buf[0xFFFE], buf[0xFFFF] = s & 255, s >> 8


def firmware(seed, version_lo, version_hi, clock=3, keys=False):
    b = bytearray(random.Random(seed).randrange(256) for _ in range(0x10000))
    b[0x4000:0x4009] = b"CH7218D" + bytes([version_lo, version_hi])
    if keys:
        make_keys(b, seed)
    else:
        b[0xF000:0xFFE0] = b"\xff" * 0xFE0
    set_header(b, clock << 6)
    return b


def ns(**k):
    return argparse.Namespace(vid=None, pid=None, **k)


class SimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dev_fw = firmware(5, 0x99, 84, keys=True)       # "V09.09.84" auf dem Gerät
        self.new_fw = firmware(42, 0x99, 81)                 # "V09.09.81" als Update
        self.img_path = os.path.join(self.tmp, "CH7218A-IMG.G607E.09.09.08.IMG")
        T._write_bytes(self.img_path, self.new_fw)

    def use(self, dev):
        T.find_device = lambda vid=None, pid=None, trace=None: (T.Chip(dev, trace), 0x7218)
        return dev

    def flash(self, dev):
        self.use(dev)
        T.cmd_flash(ns(img=self.img_path, yes=True, no_backup=False, outdir=self.tmp, trace=None))

    def test_version_parsing(self):
        self.assertEqual(T.fw_version_in_image(self.new_fw), "V09.09.81")
        dev = self.use(FakeCH7218(self.dev_fw))
        self.assertEqual(T.Chip(dev).version_str(), "V09.09.84")

    def test_flash_60k_path_keeps_key_sector(self):
        dev = FakeCH7218(self.dev_fw, clock=3)
        self.flash(dev)
        self.assertEqual(dev.flash[:0xF000], self.new_fw[:0xF000])
        self.assertEqual(dev.flash[0xF000:], self.dev_fw[0xF000:])
        self.assertEqual(dev.erases[0], (0x52, 0))

    def test_flash_64k_path_merges_device_keys(self):
        dev = FakeCH7218(self.dev_fw, clock=2)
        self.flash(dev)
        exp = bytearray(self.new_fw)
        exp[0xF200:0xF300] = self.dev_fw[0xF200:0xF300]
        exp[0xF800:0xFFE0] = self.dev_fw[0xF800:0xFFE0]
        self.assertEqual(dev.flash, exp)
        self.assertTrue(T.check_key_info(dev.flash)[0])

    def test_bad_keys_abort_before_erase(self):
        bad = bytearray(self.dev_fw)
        bad[0xF900] ^= 0xFF
        dev = FakeCH7218(bad, clock=2)
        with self.assertRaises(T.ToolError):
            self.flash(dev)
        self.assertEqual(dev.flash, bad)
        self.assertEqual(dev.erases, [])

    def test_retry_after_transient_fault(self):
        dev = FakeCH7218(self.dev_fw, clock=3, faults=1)
        self.flash(dev)
        self.assertEqual(dev.flash[:0xF000], self.new_fw[:0xF000])

    def test_fail_after_four_attempts(self):
        dev = FakeCH7218(self.dev_fw, clock=3, faults=99)
        with self.assertRaises(T.ToolError):
            self.flash(dev)
        self.assertEqual(len([e for e in dev.erases if e[0] == 0x52]), 4)

    def test_eepram_path(self):
        dev = FakeCH7218(self.dev_fw, eepram=True)
        self.flash(dev)
        self.assertEqual(dev.flash[:0xF000], self.new_fw[:0xF000])
        self.assertEqual(dev.flash[0xF000:0xFFE0], self.dev_fw[0xF000:0xFFE0])
        self.assertEqual(dev.flash[0xFFE0:], self.new_fw[0xFFE0:])

    def test_backup_flash_restore_roundtrip(self):
        dev = self.use(FakeCH7218(self.dev_fw, clock=3))
        bk = os.path.join(self.tmp, "ch7218-backup-test.bin")
        T.cmd_backup(ns(output=bk))
        self.flash(dev)
        self.assertNotEqual(dev.flash, self.dev_fw)
        T.cmd_restore(ns(backup=bk, yes=True, outdir=self.tmp, trace=None))
        self.assertEqual(dev.flash, self.dev_fw)

    def test_restore_refuses_foreign_backup(self):
        other = firmware(7, 0x99, 84, keys=True)
        p = os.path.join(self.tmp, "other.bin")
        T._write_bytes(p, other)
        dev = self.use(FakeCH7218(self.dev_fw, clock=3))
        with self.assertRaises(T.ToolError):
            T.cmd_restore(ns(backup=p, yes=True, outdir=self.tmp, trace=None))
        self.assertEqual(dev.flash, self.dev_fw)
        self.assertEqual(dev.erases, [])

    def test_restore_refuses_corrupt_or_short_backup(self):
        bad = bytearray(self.dev_fw)
        bad[0xF210] ^= 0x55
        for data in (bad, self.dev_fw[:1000]):
            p = os.path.join(self.tmp, "x.bin")
            T._write_bytes(p, data)
            dev = self.use(FakeCH7218(self.dev_fw, clock=3))
            with self.assertRaises(T.ToolError):
                T.cmd_restore(ns(backup=p, yes=True, outdir=self.tmp, trace=None))
            self.assertEqual(dev.erases, [])

    def test_img_name_rules(self):
        cases = {
            "CH7218A-IMG.G607E.09.09.08.IMG": True,
            "CH7218A-IMG.G607E.07.09.08.IMG": False,
            "CH7218A-IMG.G607E.05.03.08.IMG": False,
            "CH7218A-IMG.G607E.05.04.08.IMG": True,
            "firmware.img": False,
        }
        for name, ok in cases.items():
            p = os.path.join(self.tmp, name)
            T._write_bytes(p, self.new_fw)
            if ok:
                T.load_img(p)
            else:
                with self.assertRaises(T.ToolError):
                    T.load_img(p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
