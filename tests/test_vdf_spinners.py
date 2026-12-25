"""VDF spinner records, decoded the way the engine reads them."""

import math
import struct
import unittest

import _bootstrap  # noqa: F401
from bz98tools import semantics


def record(name, parent="WORLD", part_class=60, matrix=(1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)):
    return struct.pack("<8s12f8s7fii", name.encode(), *matrix, parent.encode(), *([0.0] * 7), part_class, 0)


def engine_rate(records, slot):
    """NewObj: class at +0x5C, Target vector at +0x68 of a 100-byte record."""
    if struct.unpack_from("<i", records[slot], 92)[0] != 15:
        return None
    return struct.unpack_from("<3f", b"".join(records), slot * 100 + 0x68)


def helper(name, target, rate):
    return record(name, target, 15, (*rate, 0, 1, 0, 0, 0, 1, 0, 0, 0))


class VdfSpinnerTests(unittest.TestCase):
    def setUp(self):
        self.records = [
            record("abc11bdy"),
            record("abc11rot", "abc11bdy"),
            helper("abc11spn", "abc11rot", (math.tau, math.pi, -math.tau)),
            record("abc11kid", "abc11spn"),
        ]

    def test_engine_reads_the_authored_rate_from_the_target(self):
        self.assertEqual(semantics.pack_vdf_spinners(self.records, 4, [2]), [])
        self.assertIsNone(engine_rate(self.records, 0))
        for got, want in zip(engine_rate(self.records, 1), (1.0, 0.5, -1.0)):
            self.assertAlmostEqual(got, want, places=6)
        self.assertTrue(all(len(raw) == 100 for raw in self.records))

    def test_import_restores_the_helper(self):
        semantics.pack_vdf_spinners(self.records, 4, [2])
        back, targets = semantics.unpack_vdf_spinners(self.records, 4)
        self.assertEqual(targets, {1})
        self.assertEqual(back[2][:8], b"abc11spn")
        self.assertEqual(back[3][56:64], b"abc11spn")  # its child follows the name
        for got, want in zip(struct.unpack_from("<3f", back[2], 8), (math.tau, math.pi, -math.tau)):
            self.assertAlmostEqual(got, want, places=5)

    def test_two_helpers_keep_different_names(self):
        records = self.records[:3] + [record("abc11tw2"), helper("abc11sp2", "abc11tw2", (0, 1, 0))]
        semantics.pack_vdf_spinners(records, 5, [2, 4])
        self.assertNotEqual(records[2][:4], records[4][:4])
        back, targets = semantics.unpack_vdf_spinners(records, 5)
        self.assertEqual(targets, {1, 3})
        self.assertNotEqual(back[2][:8], back[4][:8])

    def test_files_from_older_exporters_are_left_alone(self):
        back, targets = semantics.unpack_vdf_spinners(self.records, 4)
        self.assertEqual((back, targets), (self.records, set()))

    def test_a_target_with_an_engine_role_is_reported(self):
        self.records[1] = record("abc11tur", "abc11bdy", 65)
        warnings = semantics.pack_vdf_spinners(self.records, 4, [2])
        self.assertTrue(any("type 65" in w for w in warnings))


if __name__ == "__main__":
    unittest.main()
