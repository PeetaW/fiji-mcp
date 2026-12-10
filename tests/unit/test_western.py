import csv
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, TiffImagePlugin

from fiji_mcp.western import analyze_western_blot, prepare_candidates, quantify


def _save(path, values, tags=None):
    Image.fromarray(values).save(path, tiffinfo=tags or {})
    return path


def _pair(sample, x):
    return {
        "sample": sample,
        "target": [x, 3, 3, 2],
        "target_background": [x, 7, 3, 2],
        "control": [x, 4, 3, 2],
        "control_background": [x, 8, 3, 2],
    }


def _images(tmp_path):
    target = np.full((14, 16), 1000, dtype=np.uint16)
    target[3:5, 1:4] = 800
    target[3:5, 9:12] = 700
    control = np.full((16, 18), 80, dtype=np.uint8)
    control[4:6, 1:4] = 120
    control[4:6, 9:12] = 100
    return _save(tmp_path / "Target.tif", target), _save(tmp_path / "Control.tif", control)


class WesternBlotTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp_path = Path(temporary.name)


    def test_paired_raw_totals_normalization_and_files(self):
        tmp_path = self.tmp_path
        target, control = _images(tmp_path)
        pairs = [_pair("A", 1), _pair("B", 9)]
        result = analyze_western_blot(
            target, tmp_path / "results", pairs=pairs, control_path=control,
            control_polarity="bright", reference="B",
        )
        first, second = result["rows"]
        assert [first["target_band_raw_sum"], first["target_background_raw_sum"]] == [4800, 6000]
        assert [first["target_net"], first["control_net"]] == [1200, 240]
        assert [first["target_over_control"], second["target_over_control"]] == [5, 15]
        self.assertAlmostEqual(first["fold_vs_reference"], 1 / 3)
        assert second["fold_vs_reference"] == 1
        assert not first["qc"] and not second["qc"]
        assert result["replay"] == (
            "WB1|Target.tif|Control.tif|A,B|2|dark|bright|1,3,3,2,1,7;9,3,3,2,9,7|"
            "1,4,3,2,1,8;9,4,3,2,9,8"
        )
        with zipfile.ZipFile(result["paths"]["target_rois"]) as archive:
            content = archive.read("001_target.roi")
            assert struct.unpack_from(">4sHBBhhhh", content) == (b"Iout", 228, 1, 0, 3, 1, 5, 4)
            assert len(archive.namelist()) == 4
        with Image.open(result["paths"]["control_overlay"]) as overlay:
            assert overlay.size == (18, 16)
        with Path(result["paths"]["csv"]).open(encoding="utf-8-sig", newline="") as handle:
            assert list(csv.DictReader(handle))[0]["target_net"] == "1200"


    def test_white_is_zero_8_bit(self):
        self.check_white_is_zero(np.uint8)

    def test_white_is_zero_16_bit(self):
        self.check_white_is_zero(np.uint16)

    def check_white_is_zero(self, dtype):
        tmp_path = self.tmp_path
        values = np.full((14, 16), 25, dtype=dtype)
        values[3:5, 1:4] = 100
        # The 8-bit Pillow writer accepts display intensities for WhiteIsZero.
        encoded = np.uint8(255) - values if dtype is np.uint8 else values
        target = _save(tmp_path / "inverted.tif", encoded, {262: 0})
        _, control = _images(tmp_path)
        result = quantify(target, [_pair("A", 1)], {"polarity": "auto", "control_polarity": "light"}, control_path=control)
        assert result["metadata"]["target"]["inverted_lut"]
        row = result["rows"][0]
        assert row["target_band_raw_mean"] == 100
        assert row["target_background_raw_mean"] == 25
        assert row["target_net"] == 450


    def test_imagej_inverted_lut(self):
        tmp_path = self.tmp_path
        values = np.full((14, 16), 20, dtype=np.uint8)
        values[3:5, 1:4] = 200
        lut = bytes(range(255, -1, -1)) * 3
        tags = TiffImagePlugin.ImageFileDirectory_v2()
        tags.tagtype[50838] = TiffImagePlugin.TiffTags.LONG
        tags.tagtype[50839] = TiffImagePlugin.TiffTags.UNDEFINED
        tags[50838] = (12, 768)
        # TIFF little-endian ImageJ metadata type identifiers read in reverse byte order.
        tags[50839] = b"JIJIstul" + struct.pack("<I", 1) + lut
        target = _save(tmp_path / "inverted_lut.tif", values, tags)
        _, control = _images(tmp_path)
        result = quantify(target, [_pair("A", 1)], {"control_polarity": "bright"}, control_path=control)
        assert result["metadata"]["target"]["inverted_lut"]
        assert result["rows"][0]["target_net"] == 1080


    def test_flags_invalid_reference_and_endpoint(self):
        tmp_path = self.tmp_path
        values = np.full((14, 16), 100, dtype=np.uint8)
        values[3:5, 1:4] = 0
        target = _save(tmp_path / "endpoints.tif", values)
        _, control = _images(tmp_path)
        result = quantify(
            target, [_pair("A", 1), _pair("B", 9)], {"control_polarity": "bright", "reference": "B"},
            control_path=control,
        )
        first, second = result["rows"]
        assert first["target_band_min_count"] == 6
        assert first["qc"] == ["target_band_endpoint", "invalid_reference"]
        assert first["fold_vs_reference"] is None
        assert second["target_over_control"] is None
        assert second["qc"] == ["nonpositive_target", "invalid_reference"]


    def test_geometry_rejects_overlap_mismatched_sizes_and_bounds(self):
        tmp_path = self.tmp_path
        target, control = _images(tmp_path)
        pair = _pair("A", 1)
        with self.assertRaisesRegex(ValueError, "overlap"):
            quantify(target, [pair], {})
        for rect, reason in (
            ([1, 8, 2, 3], "sizes must match"),
            ([1, 15, 3, 2], "outside the image"),
            ([1, 8, 3, 0], "has no area"),
            ([True, 8, 3, 2], "with integers"),
        ):
            with self.assertRaisesRegex(ValueError, reason):
                quantify(target, [{**pair, "control_background": rect}], {}, control_path=control)


    def test_candidates_provisional_and_reusable(self):
        tmp_path = self.tmp_path
        values = np.full((64, 100), 210, dtype=np.uint8)
        for x in (12, 64):
            values[13:17, x:x + 20] = 60
            values[45:49, x:x + 20] = 120
        target = _save(tmp_path / "paired.tif", values)
        proposals = prepare_candidates(target, {"lane_count": 2})
        assert proposals["status"] == "review_required"
        assert not proposals["rows"]
        result = quantify(target, proposals, {"reference": 1})
        assert all(row["target_net"] > 0 and row["control_net"] > 0 for row in result["rows"])
        self.assertAlmostEqual(result["rows"][1]["fold_vs_reference"], 1)


    def test_rejects_rgb_and_multiple_pages(self):
        tmp_path = self.tmp_path
        rgb = _save(tmp_path / "rgb.tif", np.full((5, 5, 3), 100, dtype=np.uint8))
        with self.assertRaisesRegex(ValueError, "grayscale"):
            prepare_candidates(rgb, {"lane_count": 1})
        pages = tmp_path / "pages.tif"
        plane = Image.new("L", (5, 5), 5)
        plane.save(pages, save_all=True, append_images=[plane])
        with self.assertRaisesRegex(ValueError, "single-page"):
            prepare_candidates(pages, {"lane_count": 1})
