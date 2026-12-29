"""Build and verify dd_assets.pak (ZIP_STORED) from a genuine Steam Darkest Dungeon install + Switch diff layer / base APK."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import struct
import tempfile
from typing import Callable, Container, Dict, List, Optional, Set, Tuple
import zipfile

from . import __version__
from .cutscenes import AudioTrack, encode_movie, inspect_movie
from .dds_encoder import png_bytes_to_dds
from .steam_detect import runtime_dlc
from .zip32 import open_zip32

ROMFS = "assets/nx/romfs/"
OVERLAY = "assets/nx/overlay/"
# The root filelist also references these files outside the asset directories.
# Only take the built-in preview from mods/, never a user's installed mods.
ROMFS_EXTRA_FILES = ("svn_revision.txt", "pin", "steam_appid.txt", "mods/preview_icon.png")
REQUIRED_ROMFS = ROMFS_EXTRA_FILES + (
    "audio/master_banks/master_bank.bank",
    "fe_flow/fe_flow.layout.darkest",
    "fe_flow/texture_pipeline_config.csv",
    "fonts/fonts.darkest",
    "localization/english.loc2",
    "video/house_of_ruin.mp4",
    "video/old_road.mp4",
    "video/epilog.mp4",
)
ROMFS_ROOT_DIRS = (
    "activity_log",
    "analytics",
    "audio",
    "campaign",
    "colours",
    "curios",
    "cursors",
    "dungeons",
    "effects",
    "fe_flow",
    "fonts",
    "fx",
    "game_over",
    "heroes",
    "inventory",
    "loading_screen",
    "localization",
    "loot",
    "maps",
    "modes",
    "monsters",
    "overlays",
    "panels",
    "props",
    "raid",
    "raid_results",
    "scripts",
    "scrolls",
    "shaders",
    "shared",
    "trinkets",
    "upgrades",
    "user_information",
    "video",
)

EXTRA_SKIP_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}


def default_switch_diff_path() -> Optional[Path]:
    """Locate bundled switch-runtime/switch-diff-layer.zip relative to repo root or CWD."""
    candidates = (
        Path(__file__).resolve().parents[2] / "switch-runtime" / "switch-diff-layer.zip",
        Path.cwd() / "switch-runtime" / "switch-diff-layer.zip",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


@dataclass
class BuildOptions:
    steam_dir: Path
    base_apk: Path
    output_pak: Path
    texture_mode: str = "dds"       # "dds" or "png"
    audio_source: str = "auto"      # "auto", "base", or "steam"
    include_base_dlcs: bool = True  # retain base APK DLCs if Steam copy lacks them
    workers: int = 8
    progress_cb: Optional[Callable[[str, int, int], None]] = None


@dataclass
class VerifyResult:
    ok: bool
    total_entries: int
    total_bytes: int
    checked_csv_rows: int
    non_stored_entries: List[str] = field(default_factory=list)
    missing_entries: List[str] = field(default_factory=list)
    size_mismatches: List[str] = field(default_factory=list)
    manifest: Optional[dict] = None
    runtime_errors: List[str] = field(default_factory=list)
    video_audio: Dict[str, AudioTrack] = field(default_factory=dict)


def _fsb5_mode(raw: bytes) -> Optional[int]:
    pos = raw.find(b"FSB5")
    if pos < 0 or pos + 28 > len(raw):
        return None
    return struct.unpack_from("<I", raw, pos + 24)[0]


def _find_ffmpeg() -> Optional[str]:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        return ffmpeg
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError, OSError):
        return None


def _parse_filelist_rows(raw_csv: bytes) -> List[Tuple[str, str, int]]:
    rows: List[Tuple[str, str, int]] = []
    for line in raw_csv.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(",")
        if len(parts) < 3:
            continue
        vpath = parts[0].strip()
        apath = parts[1].strip()
        try:
            sz = int(parts[2].strip())
        except ValueError:
            sz = 0
        rows.append((vpath, apath, sz))
    return rows


def _write_stored_bytes(zf: zipfile.ZipFile, arcname: str, data: bytes) -> None:
    info = zipfile.ZipInfo(arcname)
    info.compress_type = zipfile.ZIP_STORED
    zf.writestr(info, data)


def _should_keep_raw_png(rel_path: str, raw_png_set: Set[str]) -> bool:
    if rel_path in raw_png_set:
        return True
    low = rel_path.lower()
    fname = low.rsplit("/", 1)[-1]
    return "colour_grade" in fname or fname == "tint.png"


def _rebuild_scoped_filelist(
    prefix: str,
    fallback_prefix: Optional[str],
    actual_sizes: Dict[str, int],
    base_csv_bytes: Optional[bytes],
    texture_mode: str,
    raw_png_set: Set[str],
) -> bytes:
    """Rebuild a 100%-accurate filelist.csv with exact byte sizes against actual_sizes."""
    base_rows = _parse_filelist_rows(base_csv_bytes) if base_csv_bytes else []
    out_lines: List[str] = []
    seen_actual: Set[str] = set()
    seen_virtual: Set[str] = set()

    def lookup(rel: str) -> Optional[Tuple[str, int]]:
        k1 = prefix + rel
        if k1 in actual_sizes:
            return k1, actual_sizes[k1]
        if fallback_prefix:
            k2 = fallback_prefix + rel
            if k2 in actual_sizes:
                return k2, actual_sizes[k2]
        return None

    for vpath, apath, _old_sz in base_rows:
        target_rel = apath if apath else vpath
        if texture_mode == "png" and vpath.lower().endswith(".png") and target_rel.lower().endswith(".dds"):
            hit = lookup(vpath)
            if hit:
                out_lines.append(f"{vpath},,{hit[1]}")
                seen_actual.add(hit[0])
                seen_virtual.add(vpath)
                continue
        hit = lookup(target_rel)
        if hit:
            out_lines.append(f"{vpath},{apath},{hit[1]}")
            seen_actual.add(hit[0])
            seen_virtual.add(vpath)
        elif apath.lower().endswith(".dds") and vpath.lower().endswith(".png"):
            # If kept as raw .png in Steam pass-through
            hit_png = lookup(vpath)
            if hit_png:
                out_lines.append(f"{vpath},,{hit_png[1]}")
                seen_actual.add(hit_png[0])
                seen_virtual.add(vpath)

    # DLC and feature scopes have their own filelists. Their patches must
    # never be registered as base-game files in overlay/filelist.csv.
    for full_key in sorted(actual_sizes):
        if not full_key.startswith(prefix) or full_key in seen_actual or full_key.endswith("/filelist.csv"):
            continue
        rel = full_key[len(prefix) :]
        if rel == "dlc_info.csv" or rel.startswith(("aoc/", "features/")):
            continue
        vrel = rel[:-4] + ".png" if rel.lower().endswith(".dds") else rel
        if vrel not in seen_virtual:
            out_lines.append(f"{vrel},{rel if vrel != rel else ''},{actual_sizes[full_key]}")
            seen_virtual.add(vrel)

    return ("\n".join(out_lines) + "\n").encode("utf-8")


def build_pak(opts: BuildOptions) -> VerifyResult:
    if not opts.steam_dir.is_dir():
        raise FileNotFoundError(f"Steam DarkestDungeon directory not found: {opts.steam_dir}")
    if not opts.base_apk.is_file():
        raise FileNotFoundError(f"Base APK not found: {opts.base_apk}")

    def report(stage: str, done: int, total: int) -> None:
        if opts.progress_cb:
            opts.progress_cb(stage, done, total)

    opts.output_pak.parent.mkdir(parents=True, exist_ok=True)
    # Keep an existing working PAK intact on conversion or verification failure.
    with tempfile.TemporaryDirectory(dir=opts.output_pak.parent, prefix=".dd-pak-") as td:
        temp_pak = Path(td) / "dd_assets.pak"
        _write_pak(opts, temp_pak, report)
        report("Verifying dd_assets.pak", 1, 1)
        result = verify_pak(temp_pak)
        if result.ok:
            temp_pak.replace(opts.output_pak)
        return result


def _write_pak(opts: BuildOptions, temp_pak: Path, report: Callable[[str, int, int], None]) -> None:
    actual_sizes: Dict[str, int] = {}
    base_csvs: Dict[str, bytes] = {}
    raw_png_set: Set[str] = set()

    with zipfile.ZipFile(opts.base_apk, "r") as base_zf:
        base_infos = {i.filename: i for i in base_zf.infolist() if not i.is_dir()}
        if "assets/nx/exefs/main" not in base_infos:
            raise ValueError("Base APK does not contain assets/nx/exefs/main")

        for name in base_infos:
            if name.startswith("assets/nx/") and name.endswith("/filelist.csv") and not name.startswith("assets/nx/overlay_ru/"):
                csv_bytes = base_zf.read(name)
                base_csvs[name] = csv_bytes
                for vpath, apath, _sz in _parse_filelist_rows(csv_bytes):
                    if vpath.lower().endswith(".png") and not apath:
                        raw_png_set.add(vpath)

        steam_romfs_files = [(name, opts.steam_dir / name) for name in ROMFS_EXTRA_FILES
                             if (opts.steam_dir / name).is_file()]
        for top in ROMFS_ROOT_DIRS:
            d = opts.steam_dir / top
            if not d.is_dir():
                continue
            for p in d.rglob("*"):
                if p.is_file() and p.name not in EXTRA_SKIP_NAMES:
                    rel = p.relative_to(opts.steam_dir).as_posix()
                    steam_romfs_files.append((rel, p))

        steam_dlc_dirs: Dict[str, Path] = {}
        dlc_root = opts.steam_dir / "dlc"
        if dlc_root.is_dir():
            for d in sorted(dlc_root.iterdir()):
                nx_name = runtime_dlc(d.name)
                if not d.is_dir() or nx_name is None:
                    continue
                if nx_name in steam_dlc_dirs:
                    raise ValueError(f"Duplicate Steam DLC folders: {steam_dlc_dirs[nx_name]} and {d}")
                steam_dlc_dirs[nx_name] = d

        # The diff layer has metadata and overrides even for uninstalled DLCs.
        # Resolve the active set before copying either the assets or their patches.
        dlcs_included = set(steam_dlc_dirs)
        if opts.include_base_dlcs:
            for name in base_infos:
                if name.startswith("assets/nx/aoc/") and not name.lower().endswith(("/filelist.csv", "/dlc_info.csv", ".loc")):
                    dlcs_included.add(name.split("/")[3])

        with open_zip32(temp_pak) as out_zf:
            # 1. exefs/main from base APK
            exes_bytes = base_zf.read("assets/nx/exefs/main")
            _write_stored_bytes(out_zf, "assets/nx/exefs/main", exes_bytes)
            actual_sizes["assets/nx/exefs/main"] = len(exes_bytes)

            # 2. overlay/ non-CSV files from base APK (excluding overlay_ru/ and deferring all filelist.csv)
            overlay_names = [
                n
                for n in sorted(base_infos)
                if n.startswith(OVERLAY) and not n.endswith("/filelist.csv")
                and (not n.startswith(OVERLAY + "aoc/") or n.split("/")[4] in dlcs_included)
            ]
            report("Copying Switch overlay UI layer", 0, len(overlay_names))
            for idx, n in enumerate(overlay_names, 1):
                data = base_zf.read(n)
                _write_stored_bytes(out_zf, n, data)
                actual_sizes[n] = len(data)
                if idx % 50 == 0:
                    report("Copying Switch overlay UI layer", idx, len(overlay_names))

            # 3. Map Steam romfs + DLC tasks
            steam_covered_arcs: Set[str] = set()
            conversion_tasks: List[Tuple[str, Path, str]] = []

            for rel, src_path in steam_romfs_files:
                low = rel.lower()
                if low.endswith(".png"):
                    if opts.texture_mode == "png" or _should_keep_raw_png(rel, raw_png_set):
                        arc = f"assets/nx/romfs/{rel}"
                        conversion_tasks.append((arc, src_path, "copy"))
                    else:
                        arc = f"assets/nx/romfs/{rel[:-4]}.dds"
                        conversion_tasks.append((arc, src_path, "dds"))
                    steam_covered_arcs.add(arc)
                    steam_covered_arcs.add(f"assets/nx/romfs/{rel}")
                elif low.endswith(".ogv"):
                    arc = f"assets/nx/romfs/{rel[:-4]}.mp4"
                    conversion_tasks.append((arc, src_path, "video"))
                    steam_covered_arcs.add(arc)
                elif low.endswith(".bank"):
                    arc = f"assets/nx/romfs/{rel}"
                    use_base = False
                    if opts.audio_source == "base" and arc in base_infos:
                        use_base = True
                    elif opts.audio_source == "auto" and arc in base_infos:
                        sw_mode = _fsb5_mode(base_zf.read(arc)[:64])
                        pc_mode = _fsb5_mode(src_path.read_bytes()[:64])
                        if sw_mode is not None and pc_mode is not None and sw_mode != pc_mode:
                            use_base = True
                    if not use_base:
                        conversion_tasks.append((arc, src_path, "copy"))
                        steam_covered_arcs.add(arc)
                elif rel == "filelist.csv":
                    continue
                else:
                    arc = f"assets/nx/romfs/{rel}"
                    conversion_tasks.append((arc, src_path, "copy"))
                    steam_covered_arcs.add(arc)

            for dlc_nx_name, dlc_src_dir in sorted(steam_dlc_dirs.items()):
                for p in dlc_src_dir.rglob("*"):
                    if not p.is_file() or p.name in EXTRA_SKIP_NAMES:
                        continue
                    rel = p.relative_to(dlc_src_dir).as_posix()
                    if rel.endswith("filelist.csv"):
                        continue
                    low = rel.lower()
                    if low.endswith(".png"):
                        keep_raw = opts.texture_mode == "png" or _should_keep_raw_png(rel, raw_png_set)
                        arc = f"assets/nx/aoc/{dlc_nx_name}/{rel if keep_raw else rel[:-4] + '.dds'}"
                        kind = "copy" if keep_raw else "dds"
                    elif low.endswith(".ogv"):
                        arc = f"assets/nx/aoc/{dlc_nx_name}/{rel[:-4]}.mp4"
                        kind = "video"
                    elif low.endswith(".bank") and opts.audio_source != "steam":
                        arc = f"assets/nx/aoc/{dlc_nx_name}/{rel}"
                        if opts.audio_source == "base" and arc in base_infos:
                            continue
                        if opts.audio_source == "auto" and arc in base_infos:
                            sw_mode = _fsb5_mode(base_zf.read(arc)[:64])
                            pc_mode = _fsb5_mode(p.read_bytes()[:64])
                            if sw_mode is not None and pc_mode is not None and sw_mode != pc_mode:
                                continue
                        kind = "copy"
                    else:
                        arc = f"assets/nx/aoc/{dlc_nx_name}/{rel}"
                        kind = "copy"
                    conversion_tasks.append((arc, p, kind))
                    steam_covered_arcs.add(arc)
                    steam_covered_arcs.add(f"assets/nx/aoc/{dlc_nx_name}/{rel}")

            # A missing encoder used to silently discard videos, including the
            # opening movie, and then remove their rows from both filelists.
            ffmpeg = _find_ffmpeg() if any(t[2] == "video" for t in conversion_tasks) else None
            if not ffmpeg and any(kind == "video" and arc not in base_infos for arc, _, kind in conversion_tasks):
                raise ValueError("Missing FFmpeg for Steam .ogv videos. Install imageio-ffmpeg or add ffmpeg to PATH.")

            # 4. Run multithreaded conversion of Steam assets and write ZIP_STORED
            total_tasks = len(conversion_tasks)
            report("Converting Steam assets", 0, total_tasks)

            def process_one(item: Tuple[str, Path, str]) -> Tuple[str, bytes]:
                arc, src_path, kind = item
                if kind == "copy":
                    return arc, src_path.read_bytes()
                if kind == "dds":
                    return arc, png_bytes_to_dds(src_path, prefer_texconv=True)
                if kind == "video":
                    return arc, encode_movie(src_path, ffmpeg) if ffmpeg else base_zf.read(arc)
                raise ValueError(f"Unknown conversion: {kind}")

            completed = 0
            with ThreadPoolExecutor(max_workers=max(1, opts.workers)) as pool:
                # Let as_completed release each payload once written, including
                # the large movie and audio banks from a full DLC install.
                for fut in as_completed(pool.submit(process_one, t) for t in conversion_tasks):
                    arc, payload = fut.result()
                    completed += 1
                    _write_stored_bytes(out_zf, arc, payload)
                    actual_sizes[arc] = len(payload)
                    if completed % 250 == 0 or completed == total_tasks:
                        report("Converting Steam assets", completed, total_tasks)

            # 5. Copy Switch-only diff entries & base APK audio/DLC fallback
            report("Merging Switch diff layer & DLCs", 0, 1)
            for name in sorted(base_infos):
                if name.endswith("/filelist.csv") or name in actual_sizes or name in steam_covered_arcs:
                    continue
                if name.startswith(ROMFS) or (name.startswith("assets/nx/aoc/") and name.split("/")[3] in dlcs_included):
                    data = base_zf.read(name)
                    _write_stored_bytes(out_zf, name, data)
                    actual_sizes[name] = len(data)

            # 6. Rebuild EVERY filelist.csv (romfs, aoc/**, overlay, overlay/aoc/**) deterministically
            for csv_name, csv_bytes in sorted(base_csvs.items()):
                prefix = csv_name[: -len("filelist.csv")]
                if csv_name == "assets/nx/romfs/filelist.csv":
                    rebuilt = _rebuild_scoped_filelist(prefix, None, actual_sizes, csv_bytes, opts.texture_mode, raw_png_set)
                elif csv_name == "assets/nx/overlay/filelist.csv":
                    rebuilt = _rebuild_scoped_filelist(prefix, "assets/nx/romfs/", actual_sizes, csv_bytes, opts.texture_mode, raw_png_set)
                elif csv_name.startswith("assets/nx/overlay/aoc/"):
                    dlc_nx_name = csv_name.split("/")[4]
                    if dlc_nx_name not in dlcs_included:
                        continue
                    fb = prefix.replace("assets/nx/overlay/aoc/", "assets/nx/aoc/")
                    rebuilt = _rebuild_scoped_filelist(prefix, fb, actual_sizes, csv_bytes, opts.texture_mode, raw_png_set)
                elif csv_name.startswith("assets/nx/aoc/"):
                    dlc_nx_name = csv_name.split("/")[3]
                    if dlc_nx_name not in dlcs_included:
                        continue
                    rebuilt = _rebuild_scoped_filelist(prefix, None, actual_sizes, csv_bytes, opts.texture_mode, raw_png_set)
                else:
                    continue
                _write_stored_bytes(out_zf, csv_name, rebuilt)
                actual_sizes[csv_name] = len(rebuilt)

            # 7. Write pak-manifest.json
            manifest = {
                "converter_version": __version__,
                "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "texture_mode": opts.texture_mode,
                "audio_source": opts.audio_source,
                "dlcs": sorted(dlcs_included),
                "total_files": len(actual_sizes),
                "total_bytes": sum(actual_sizes.values()),
            }
            manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
            _write_stored_bytes(out_zf, "assets/nx/pak-manifest.json", manifest_bytes)
            actual_sizes["assets/nx/pak-manifest.json"] = len(manifest_bytes)


def verify_pak(pak_path: Path) -> VerifyResult:
    if not pak_path.is_file():
        raise FileNotFoundError(f"PAK not found: {pak_path}")
    try:
        result = _verify_archive(pak_path)
        for name, audio in result.video_audio.items():
            if not audio.compatible:
                result.ok = False
                result.runtime_errors.append(
                    f"{name}: AAC {audio.sample_rate} Hz, {audio.channels} ch. "
                    "Expected 48000 Hz stereo. Run repair-videos or reconvert."
                )
        return result
    except (zipfile.BadZipFile, ValueError, NotImplementedError) as error:
        return VerifyResult(False, 0, 0, 0, runtime_errors=[f"Unreadable PAK or manifest: {error}"])


def _filelist_target(csv_name: str, rel: str, entries: Container[str]) -> str:
    path = csv_name[:-len("filelist.csv")] + rel
    if path not in entries:
        if csv_name == OVERLAY + "filelist.csv":
            return ROMFS + rel
        if csv_name.startswith(OVERLAY + "aoc/"):
            return path.replace(OVERLAY, "assets/nx/", 1)
    return path


def _update_movie_sizes(csv_name: str, data: bytes, entries: Container[str],
                        replacements: Dict[str, bytes]) -> bytes:
    # The same movie can be listed in the base, overlay, DLC and feature CSVs.
    # Keep aliases, row order, line endings and unrelated rows byte-for-byte.
    lines = data.splitlines(keepends=True)
    for index, line in enumerate(lines):
        fields = line.split(b",")
        if len(fields) < 3:
            continue
        rel = (fields[1].strip() or fields[0].strip()).decode("utf-8", errors="replace")
        target = _filelist_target(csv_name, rel, entries)
        if target in replacements:
            fields[2] = fields[2].replace(fields[2].strip(), str(len(replacements[target])).encode(), 1)
            lines[index] = b",".join(fields)
    return b"".join(lines)


def _write_repaired_pak(source: zipfile.ZipFile, temp_pak: Path, manifest: dict,
                        replacements: Dict[str, bytes]) -> None:
    manifest_name = "assets/nx/pak-manifest.json"
    entries = set(source.namelist())
    with open_zip32(temp_pak) as target:
        for entry in source.infolist():
            name = entry.filename
            if name == manifest_name:
                continue
            if name in replacements:
                _write_stored_bytes(target, name, replacements[name])
            elif name.startswith("assets/nx/") and name.endswith("/filelist.csv"):
                rows = _update_movie_sizes(name, source.read(entry), entries, replacements)
                _write_stored_bytes(target, name, rows)
            else:
                with source.open(entry) as src, target.open(name, "w") as dst:
                    shutil.copyfileobj(src, dst, 4 * 1024 * 1024)
        files = [i for i in target.infolist() if not i.is_dir()]
        updated = dict(manifest, converter_version=__version__,
                       built_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       total_files=len(files), total_bytes=sum(i.file_size for i in files))
        _write_stored_bytes(target, manifest_name, json.dumps(updated, indent=2).encode())


def repair_videos(pak_path: Path, output: Path, report: Callable[[str], None] = print) -> VerifyResult:
    """Fix audio in an intact converter PAK without re-encoding textures or video."""
    if pak_path.resolve() == output.resolve() or (output.exists() and pak_path.samefile(output)):
        raise ValueError("Choose a different output path to preserve the original PAK.")
    report("Checking source PAK, CRCs and video tracks...")
    before = _verify_archive(pak_path)
    if not before.ok:
        return before
    if before.manifest is None:
        raise ValueError("Missing converter manifest. Rebuild the PAK from Steam.")

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".dd-repair-") as td:
        temp_pak = Path(td) / "dd_assets.pak"
        replacements: Dict[str, bytes] = {}
        with zipfile.ZipFile(pak_path) as source:
            for name, audio in before.video_audio.items():
                if audio.compatible:
                    continue
                ffmpeg = _find_ffmpeg()
                if not ffmpeg:
                    raise ValueError("Missing FFmpeg. Install imageio-ffmpeg or add ffmpeg to PATH.")
                report(f"{name}: {audio.sample_rate} Hz, {audio.channels} ch -> 48000 Hz stereo")
                movie = Path(td) / "source.mp4"
                with source.open(name) as src, movie.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                replacements[name] = encode_movie(movie, ffmpeg, copy_video=True)

            if replacements:
                report("Copying original resources and updating filelists...")
                _write_repaired_pak(source, temp_pak, before.manifest, replacements)
            else:
                report("Audio already compatible. Copying the original PAK unchanged.")
                shutil.copyfile(pak_path, temp_pak)

        report("Verifying output PAK...")
        result = verify_pak(temp_pak)
        if result.ok:
            temp_pak.replace(output)
        return result


def _verify_archive(pak_path: Path) -> VerifyResult:
    """Validate structure and codecs. Keep repairable audio parameters for the caller."""
    non_stored: List[str] = []
    missing: List[str] = []
    mismatches: List[str] = []
    runtime_errors: List[str] = []
    video_audio: Dict[str, AudioTrack] = {}
    checked_rows = 0
    manifest: Optional[dict] = None

    with zipfile.ZipFile(pak_path, "r") as zf:
        infos: Dict[str, zipfile.ZipInfo] = {}
        archive_size = pak_path.stat().st_size
        if archive_size >= 0xFFFFFFFF or len(zf.infolist()) >= 0xFFFF:
            runtime_errors.append("Archive exceeds the native ZIP32 limit. Use DDS textures and keep it below 4 GiB.")
        with pak_path.open("rb") as stream:
            stream.seek(max(0, archive_size - len(zf.comment) - 22 - 20))
            if stream.read(4) == b"PK\x06\x07":
                runtime_errors.append("ZIP64 directory is unsupported. Rebuild the PAK with the updated converter.")
        dlcs: Set[str] = set()
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            if name in infos:
                runtime_errors.append(f"Duplicate entry: {name}")
            infos[name] = info
            if info.compress_type != zipfile.ZIP_STORED:
                non_stored.append(name)
            if info.flag_bits & 1:
                return VerifyResult(False, len(zf.infolist()), archive_size, 0,
                                    runtime_errors=[f"Encrypted entry: {name}"])
            if info.extract_version == 45:
                runtime_errors.append(f"ZIP64 entry: {name}")
            for root in ("assets/nx/aoc/", OVERLAY + "aoc/"):
                if name.startswith(root):
                    dlcs.add(name[len(root):].split("/", 1)[0])

        if "assets/nx/pak-manifest.json" in infos:
            manifest = json.loads(zf.read("assets/nx/pak-manifest.json").decode("utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("Invalid pak-manifest.json")
            listed_dlcs = manifest.get("dlcs", [])
            if not isinstance(listed_dlcs, list) or not all(isinstance(name, str) for name in listed_dlcs):
                raise ValueError("Invalid dlcs in pak-manifest.json")
            if set(listed_dlcs) != dlcs:
                runtime_errors.append("DLC manifest does not match the packaged assets and overlays.")

        required = ["assets/nx/exefs/main", ROMFS + "filelist.csv", OVERLAY + "filelist.csv"]
        required.extend(ROMFS + path for path in REQUIRED_ROMFS if path.endswith(".mp4"))
        for dlc in sorted(dlcs):
            root = f"assets/nx/aoc/{dlc}/"
            required.extend((root + "dlc_info.csv", root + "filelist.csv"))
            if dlc == "dlc_the_crimson_court":
                required.extend(root + f"features/crimson_court/video/cc_part{i}.mp4" for i in (1, 2))
        for name in required:
            if name not in infos or not infos[name].file_size:
                missing.append(name)

        for csv_name in sorted(n for n in infos if n.startswith("assets/nx/") and n.endswith("/filelist.csv")):
            prefix = csv_name[: -len("filelist.csv")]

            rows = _parse_filelist_rows(zf.read(csv_name))
            if not rows:
                runtime_errors.append(f"Empty filelist: {csv_name}")
            # A conversion can lose both a file and its row. Compare against
            # the startup contract independently of the generated CSV.
            if prefix in (ROMFS, OVERLAY):
                listed = {v for v, _, size in rows if size > 0}
                for required_path in REQUIRED_ROMFS:
                    if required_path not in listed:
                        missing.append(f"{csv_name} -> {required_path} (missing or empty row)")
            for vpath, apath, expected_size in rows:
                checked_rows += 1
                rel = apath if apath else vpath
                key_label = _filelist_target(csv_name, rel, infos)
                info = infos.get(key_label)
                if info is None:
                    missing.append(f"{csv_name} -> {key_label}")
                elif info.file_size != expected_size:
                    mismatches.append(f"{key_label}: csv={expected_size}, actual={info.file_size}")

        total_bytes = sum(i.file_size for i in infos.values())
        if not (non_stored or missing or mismatches or runtime_errors):
            damaged = zf.testzip()
            if damaged:
                runtime_errors.append(f"CRC or local header check failed: {damaged}")
            else:
                for name in sorted(infos):
                    if name.startswith("assets/nx/") and "/video/" in name and name.endswith(".mp4"):
                        try:
                            with zf.open(name) as source:
                                video_audio[name] = inspect_movie(source)
                        except ValueError as error:
                            runtime_errors.append(f"{name}: {error}")

    ok = not (non_stored or missing or mismatches or runtime_errors)
    return VerifyResult(
        ok=ok,
        total_entries=len(infos),
        total_bytes=total_bytes,
        checked_csv_rows=checked_rows,
        non_stored_entries=non_stored[:25],
        missing_entries=missing[:25],
        size_mismatches=mismatches[:25],
        manifest=manifest,
        runtime_errors=runtime_errors[:25],
        video_audio=video_audio,
    )
