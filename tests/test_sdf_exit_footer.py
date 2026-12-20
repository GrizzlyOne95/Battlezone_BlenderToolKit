"""An SDF whose closing EXIT size has junk in its high bytes still reads."""
import io
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bz98tools"))
from bzrmodelporter.bzbwd2_serializer import SDFSerializer


def chunk(tag, body=b"", size=None):
    return tag + struct.pack("<i", len(body) + 8 if size is None else size) + body


class DamagedExitFooter(unittest.TestCase):
    def test_reads(self):
        junk = struct.unpack("<i", bytes((8, 0, 0xA4, 0xE2)))[0]
        data = (chunk(b"BWD2") + chunk(b"REV\0", struct.pack("<I", 8))
                + chunk(b"SGEO", struct.pack("<I", 0)) + chunk(b"EXIT")
                + chunk(b"EXIT", size=junk))
        self.assertIsNotNone(SDFSerializer(io.BytesIO(data)).read())


if __name__ == "__main__":
    unittest.main()
