"""Quantify paired rectangular Western blot ROIs using the original TIFF samples."""

import csv
import json
import re
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


ROLES = ("target", "target_background", "control", "control_background")
COLORS = ("#ff595e", "#ffca3a", "#00a9ff", "#8ac926")


@dataclass(frozen=True)
class Blot:
    path: Path
    pixels: np.ndarray
    bit_depth: int
    inverted_lut: bool
    polarity: str

    @property
    def maximum(self):
        return (1 << self.bit_depth) - 1

    @property
    def direction(self):
        return -1 if (self.polarity == "dark") != self.inverted_lut else 1

    def metadata(self):
        height, width = self.pixels.shape
        return {
            "path": str(self.path),
            "width": width,
            "height": height,
            "bit_depth": self.bit_depth,
            "inverted_lut": self.inverted_lut,
            "display_polarity": self.polarity,
            "signal_is_low_raw": self.direction < 0,
        }


def _lut_inversion(tags, white_is_zero):
    """Read the first ImageJ LUT if present, otherwise use TIFF photometric."""
    lengths = tags.get(50838, ())
    data = tags.get(50839, b"")
    if isinstance(lengths, int):
        lengths = (lengths,)
    if not lengths or not isinstance(data, bytes) or len(data) < 4:
        return white_is_zero
    endian = {b"IJIJ": ">", b"JIJI": "<"}.get(data[:4])
    if endian is None:
        return white_is_zero
    header_size = lengths[0]
    if header_size < 4 or header_size > len(data) or (header_size - 4) % 8:
        return white_is_zero
    position = header_size
    length_index = 1
    for offset in range(4, header_size, 8):
        kind, count = struct.unpack_from(endian + "4sI", data, offset)
        if count > len(lengths) - length_index:
            break
        if kind in (b"luts", b"stul") and count and lengths[length_index] >= 768:
            lut = np.frombuffer(data[position:position + 768], dtype=np.uint8)
            if lut.size == 768:
                rgb = lut.reshape(3, 256).astype(np.int16)
                difference = np.diff(rgb, axis=1)
                if np.all(difference <= 0) and np.any(difference < 0):
                    return True
                if np.all(difference >= 0) and np.any(difference > 0):
                    return False
                raise ValueError("The ImageJ LUT is not monotonic in display brightness.")
        position += sum(lengths[length_index:length_index + count])
        length_index += count
    return white_is_zero


def _read_blot(path, polarity):
    path = Path(path).resolve()
    polarity = _normalize_polarity(polarity)
    with Image.open(path) as image:
        if image.format != "TIFF" or image.n_frames != 1:
            raise ValueError("Expected a single-page grayscale TIFF.")
        tags = image.tag_v2
        description = tags.get(270, "")
        stack_count = re.search(r"(?m)^images=(\d+)\b", description) if isinstance(description, str) else None
        if stack_count and int(stack_count[1]) > 1:
            raise ValueError("ImageJ TIFF stacks require selection of a single plane.")
        bits = tags.get(258)
        photometric = tags.get(262)
        if (bits not in ((8,), (16,)) or photometric not in (0, 1)
                or tags.get(277, 1) != 1 or tags.get(339, (1,)) not in (1, (1,))):
            raise ValueError("Expected unsigned 8-bit or 16-bit grayscale TIFF samples.")
        if tags.get(274, 1) != 1:
            raise ValueError("Export the TIFF in top-left orientation before selecting ROIs.")
        bit_depth = bits[0]
        inverted = _lut_inversion(tags, photometric == 0)
        pixels = np.asarray(image)
        # Pillow normalizes WhiteIsZero 8-bit TIFFs while decoding; ImageJ uses raw codes.
        if photometric == 0 and bit_depth == 8:
            pixels = np.uint8(255) - pixels
        pixels = pixels.astype(np.uint8 if bit_depth == 8 else np.uint16, copy=False)
    return Blot(path, pixels, bit_depth, inverted, polarity)


def _read_inputs(image_path, control_path, parameters):
    target = _read_blot(image_path, parameters.get("polarity", "dark"))
    control_polarity = parameters.get("control_polarity", target.polarity)
    if control_path is None or Path(control_path).resolve() == target.path:
        # Read the pixel plane once when both sets of ROIs address the same image.
        control = target if control_polarity == target.polarity else Blot(
            target.path, target.pixels, target.bit_depth, target.inverted_lut,
            _normalize_polarity(control_polarity),
        )
    else:
        control = _read_blot(control_path, control_polarity)
    return target, control


def _normalize_polarity(polarity):
    if polarity in ("auto", "dark"):
        return "dark"
    if polarity in ("light", "bright"):
        return "bright"
    raise ValueError("polarity must be dark, bright, light, or auto.")


def _validate_rectangle(roi, blot, role):
    if (not isinstance(roi, (list, tuple)) or len(roi) != 4
            or any(type(value) is not int for value in roi)):
        raise ValueError(f"{role} must be [x, y, width, height] with integers.")
    x, y, width, height = roi
    image_height, image_width = blot.pixels.shape
    if (x < 0 or y < 0 or width <= 0 or height <= 0
            or x + width > image_width or y + height > image_height):
        raise ValueError(f"{role} rectangle is outside the image or has no area.")
    if x + width > 32767 or y + height > 32767:
        raise ValueError(f"{role} exceeds supported ImageJ integer ROI coordinates.")
    return list(roi)


def _overlaps(left, right):
    x, y, width, height = left
    xx, yy, ww, hh = right
    return x < xx + ww and xx < x + width and y < yy + hh and yy < y + height


def _validate_pairs(roi_spec, target, control):
    pairs = roi_spec.get("pairs") if isinstance(roi_spec, dict) else roi_spec
    if not isinstance(pairs, (tuple, list)) or not pairs:
        raise ValueError("At least one complete target/control ROI pair is required.")
    normalized = []
    occupied = {target.path: [], control.path: []}
    samples = set()
    expected_sizes = {}
    for index, pair in enumerate(pairs, 1):
        if not isinstance(pair, dict):
            raise ValueError(f"Lane {index} must be a mapping.")
        sample = pair.get("sample")
        if not isinstance(sample, str) or not sample.strip() or sample != sample.strip():
            raise ValueError(f"Lane {index} needs a nonempty sample label without outer spaces.")
        if any(character in sample for character in "|,\r\n"):
            raise ValueError(f"Lane {index} sample label contains a WB1 delimiter or line break.")
        if sample in samples:
            raise ValueError(f"Duplicate sample label: {sample}.")
        samples.add(sample)
        clean_pair = {"sample": sample}
        for role in ROLES:
            blot = target if role.startswith("target") else control
            roi = _validate_rectangle(pair.get(role), blot, f"Lane {index} {role}")
            band_role = role.removesuffix("_background")
            if expected_sizes.setdefault(band_role, roi[2:]) != roi[2:]:
                raise ValueError(f"All {band_role} band and background ROI sizes must match.")
            for previous_lane, previous_role, previous_roi in occupied[blot.path]:
                if _overlaps(roi, previous_roi):
                    raise ValueError(
                        f"Lane {index} {role} overlaps lane {previous_lane} {previous_role}."
                    )
            occupied[blot.path].append((index, role, roi))
            clean_pair[role] = roi
        normalized.append(clean_pair)
    return normalized


def _measurement(blot, band, background):
    x, y, width, height = band
    bx, by, _, _ = background
    signal = blot.pixels[y:y + height, x:x + width]
    local_bg = blot.pixels[by:by + height, bx:bx + width]
    area = width * height
    band_sum = int(signal.sum(dtype=np.int64))
    background_sum = int(local_bg.sum(dtype=np.int64))
    return {
        "area_pixels": area,
        "band_raw_sum": band_sum,
        "background_raw_sum": background_sum,
        "band_raw_mean": band_sum / area,
        "background_raw_mean": background_sum / area,
        "net": blot.direction * (band_sum - background_sum),
        "band_min_count": int(np.count_nonzero(signal == 0)),
        "band_max_count": int(np.count_nonzero(signal == blot.maximum)),
        "background_min_count": int(np.count_nonzero(local_bg == 0)),
        "background_max_count": int(np.count_nonzero(local_bg == blot.maximum)),
    }


def _reference_index(reference, pairs):
    if reference is None or type(reference) is int and reference == 0:
        return 0
    if type(reference) is int:
        return reference if 1 <= reference <= len(pairs) else None
    for index, pair in enumerate(pairs, 1):
        if pair["sample"] == reference:
            return index
    return None


def _wb1(target, control, pairs, selected):
    filenames = [blot.path.name for blot in (target, control)]
    if selected is None or any("|" in name or "\n" in name or "\r" in name for name in filenames):
        return None

    def pack(role):
        return ";".join(
            ",".join(map(str, pair[role] + pair[role + "_background"][:2]))
            for pair in pairs
        )

    return "|".join([
        "WB1", *filenames, ",".join(pair["sample"] for pair in pairs), str(selected),
        target.polarity, control.polarity, pack("target"), pack("control"),
    ])


def _quantify(target, control, roi_spec, parameters):
    pairs = _validate_pairs(roi_spec, target, control)
    rows = []
    reference = _reference_index(parameters.get("reference"), pairs)
    for lane, pair in enumerate(pairs, 1):
        qc = []
        row = {"lane": lane, "sample": pair["sample"], "reference_lane": reference}
        for role, blot in (("target", target), ("control", control)):
            measured = _measurement(blot, pair[role], pair[role + "_background"])
            row.update({f"{role}_{key}": value for key, value in measured.items()})
            for source, rect in (("band", pair[role]), ("background", pair[role + "_background"])):
                row.update({f"{role}_{source}_{axis}": value for axis, value in zip(("x", "y", "w", "h"), rect)})
                if measured[f"{source}_min_count"] or measured[f"{source}_max_count"]:
                    qc.append(f"{role}_{source}_endpoint")
            if measured["net"] <= 0:
                qc.append(f"nonpositive_{role}")
        row["target_over_control"] = (
            row["target_net"] / row["control_net"]
            if not qc else None
        )
        row["qc"] = qc
        rows.append(row)

    reference_ratio = rows[reference - 1]["target_over_control"] if reference else None
    reference_qc = rows[reference - 1]["qc"] if reference else ()
    reference_endpoint = any(flag.endswith("_endpoint") for flag in reference_qc)
    for row in rows:
        ratio = row["target_over_control"]
        row["fold_vs_reference"] = ratio / reference_ratio if ratio is not None and reference_ratio else None
        if reference is None or (reference and reference_ratio is None):
            row["qc"].append("invalid_reference")
        if reference_endpoint:
            row["qc"].append("reference_endpoint")
    return {
        "status": "quantified",
        "pairs": pairs,
        "rows": rows,
        "metadata": {"target": target.metadata(), "control": control.metadata(), "reference_lane": reference},
        "replay": _wb1(target, control, pairs, reference),
    }


def quantify(image_path, roi_spec, parameters, *, control_path=None):
    """Quantify supplied ROIs; coordinates are zero-based [x, y, width, height]."""
    target, control = _read_inputs(image_path, control_path, parameters)
    return _quantify(target, control, roi_spec, parameters)


def _smooth(profile, width):
    padding = width // 2
    kernel = np.full(2 * padding + 1, 1 / (2 * padding + 1))
    return np.convolve(np.pad(profile, padding, mode="edge"), kernel, mode="valid")


def _propose_band_rois(blot, start, end, lane_count):
    region = blot.pixels[start:end].astype(np.float64)
    height, width = region.shape
    if height < 4 or width < 4 * lane_count:
        raise ValueError("The image region is too small to propose distinct band and background ROIs.")

    # Remove row offsets for the lane profile and column offsets for the band profile.
    lane_signal = blot.direction * (region - np.median(region, axis=1, keepdims=True))
    lane_score = _smooth(np.maximum(lane_signal, 0).mean(axis=0), max(1, width // (8 * lane_count)))
    limits = [0]
    radius = width // (6 * lane_count)
    for lane in range(1, lane_count):
        boundary = round(lane * width / lane_count)
        choices = range(boundary - radius, boundary + radius + 1)
        limits.append(min(choices, key=lambda column: (lane_score[column], abs(column - boundary))))
    limits.append(width)
    pitch = min(right - left for left, right in zip(limits, limits[1:]))
    roi_width = max(1, round(0.7 * pitch))
    band_signal = blot.direction * (region - np.median(region, axis=0, keepdims=True))
    # Estimate a common row from all lanes, then accommodate modest lane-to-lane drift.
    row_score = _smooth(band_signal.mean(axis=1), max(1, height // 40))
    max_peak = row_score.max()
    center_y = int(min(np.flatnonzero(row_score == max_peak), key=lambda row: abs(row - (height - 1) / 2)))
    upper, lower = center_y, center_y + 1
    while upper > 0 and row_score[upper - 1] > max_peak / 2:
        upper -= 1
    while lower < height and row_score[lower] > max_peak / 2:
        lower += 1
    roi_height = min(max(1, lower - upper), max(1, height // 4))
    rois = []
    for lane, (left, right) in enumerate(zip(limits, limits[1:])):
        section = lane_score[left:right]
        max_lane = section.max()
        center_x = min(np.flatnonzero(section == max_lane), key=lambda column: abs(column - (right - left - 1) / 2))
        x = int(np.clip(left + center_x - roi_width // 2, left, right - roi_width))
        local_score = _smooth(band_signal[:, x:x + roi_width].mean(axis=1), max(1, roi_height // 2))
        search = max(roi_height, height // 12)
        candidates = range(max(0, center_y - search), min(height, center_y + search + 1))
        lane_y = max(candidates, key=lambda row: (local_score[row], -abs(row - center_y)))
        y = max(0, min(lane_y - roi_height // 2, height - roi_height))
        gap = max(1, roi_height // 2)
        neighbors = (y - roi_height - gap, y + roi_height + gap)
        valid = [by for by in neighbors if 0 <= by <= height - roi_height]
        if not valid:
            valid = [by for by in (y - roi_height, y + roi_height) if 0 <= by <= height - roi_height]
        # Use a fixed tie-breaking direction and avoid choosing the most favorable net signal.
        by = valid[lane % len(valid)]
        rois.append(([x, start + y, roi_width, roi_height], [x, start + by, roi_width, roi_height]))
    return rois


def _propose(target, control, parameters):
    lane_count = parameters.get("lane_count")
    if type(lane_count) is not int or lane_count <= 0:
        raise ValueError("lane_count must be a positive integer when proposing ROIs.")
    same_source = target.path == control.path
    target_height = target.pixels.shape[0]
    split = target_height // 2 if same_source else target_height
    target_rois = _propose_band_rois(target, 0, split, lane_count)
    control_rois = _propose_band_rois(control, split if same_source else 0, control.pixels.shape[0], lane_count)
    pairs = _validate_pairs([
        {
            "sample": f"Lane {lane}",
            "target": signal[0],
            "target_background": signal[1],
            "control": loading[0],
            "control_background": loading[1],
        }
        for lane, (signal, loading) in enumerate(zip(target_rois, control_rois), 1)
    ], target, control)
    warnings = ["Review each proposed band and background, and verify sample pairing before quantification."]
    if same_source:
        warnings.append("For one TIFF, proposals assume targets occupy the upper half and controls the lower half.")
    return {
        "status": "review_required",
        "pairs": pairs,
        "rows": [],
        "metadata": {"target": target.metadata(), "control": control.metadata()},
        "warnings": warnings,
        "replay": None,
    }


def prepare_candidates(image_path, parameters, *, control_path=None):
    """Propose left-to-right lane pairs. No signal is reported until ROIs are supplied."""
    target, control = _read_inputs(image_path, control_path, parameters)
    return _propose(target, control, parameters)


def _roi_bytes(rect):
    x, y, width, height = rect
    data = bytearray(64)
    struct.pack_into(">4sHBBhhhh", data, 0, b"Iout", 228, 1, 0, y, x, y + height, x + width)
    return bytes(data)


def _write_roi_zip(path, pairs, roles):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for lane, pair in enumerate(pairs, 1):
            for role in roles:
                archive.writestr(f"{lane:03d}_{role}.roi", _roi_bytes(pair[role]))


def _write_overlay(path, blot, pairs, roles):
    values = blot.pixels.astype(np.float64)
    low, high = np.percentile(values, (1, 99))
    if low == high:
        low, high = float(values.min()), float(values.max())
    shade = (np.clip(255 * (values - low) / (high - low), 0, 255)
             if high > low else np.full(values.shape, 127))
    if blot.inverted_lut:
        shade = 255 - shade
    preview = Image.fromarray(shade.astype(np.uint8)).convert("RGB")
    draw = ImageDraw.Draw(preview)
    for lane, pair in enumerate(pairs, 1):
        for role in roles:
            x, y, width, height = pair[role]
            color = COLORS[ROLES.index(role)]
            draw.rectangle((x, y, x + width - 1, y + height - 1), outline=color)
            draw.text((x, max(0, y - 11)), str(lane), fill=color, stroke_width=1, stroke_fill="black")
    preview.save(path)


def _write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            sample = row["sample"]
            if sample.startswith(("=", "+", "-", "@")):
                sample = "'" + sample
            writer.writerow({**row, "sample": sample, "qc": ";".join(row["qc"])})


def analyze_western_blot(
    image_path, output_dir, *, pairs=None, lane_count=None, polarity="dark",
    control_path=None, control_polarity=None, reference=None,
):
    """Write paired WB analysis or provisional ROI proposals to an output directory."""
    parameters = {"lane_count": lane_count, "polarity": polarity, "reference": reference}
    if control_polarity is not None:
        parameters["control_polarity"] = control_polarity
    target, control = _read_inputs(image_path, control_path, parameters)
    result = _propose(target, control, parameters) if pairs is None else _quantify(target, control, pairs, parameters)

    directory = Path(output_dir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    sources = (("target", target, ROLES[:2]), ("control", control, ROLES[2:]))
    if target.path == control.path:
        sources = (("paired", target, ROLES),)
    prefix = "candidate" if pairs is None else "western"
    paths = {}
    for label, blot, roles in sources:
        roi_path = directory / f"{prefix}_{label}_rois.zip"
        overlay_path = directory / f"{prefix}_{label}_overlay.png"
        _write_roi_zip(roi_path, result["pairs"], roles)
        _write_overlay(overlay_path, blot, result["pairs"], roles)
        paths[f"{label}_rois"] = str(roi_path)
        paths[f"{label}_overlay"] = str(overlay_path)
    if result["rows"]:
        csv_path = directory / "western_measurements.csv"
        _write_csv(csv_path, result["rows"])
        paths["csv"] = str(csv_path)
    json_path = directory / f"{prefix}_results.json"
    paths["json"] = str(json_path)
    result["paths"] = paths
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
