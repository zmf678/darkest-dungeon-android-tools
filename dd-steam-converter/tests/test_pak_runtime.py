"""Reproduce issue #1 with small synthetic Steam and runtime directories."""

from functools import lru_cache
import io
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import av

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dd_converter import pak_builder as pak
from dd_converter.steam_detect import runtime_dlc


MOVIES = ("video/house_of_ruin", "video/old_road", "video/epilog")
BASE_FILES = (
    "pin", "steam_appid.txt", "svn_revision.txt", "mods/preview_icon.png",
    "audio/master_banks/master_bank.bank", "fe_flow/fe_flow.layout.darkest",
    "fonts/fonts.darkest", "localization/english.loc2",
)
FIRE = "dlc_the_fire_s_edge"
INTRO = pak.ROMFS + "video/house_of_ruin.mp4"


@lru_cache
def movie(rate=48000, channels=2, ogv=False):
    """A few black frames with silent audio, independent of any Steam installation."""
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / ("test.ogv" if ogv else "test.mp4")
        subprocess.run([
            pak._find_ffmpeg(), "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=black:s=64x64:r=25",
            "-f", "lavfi", "-i", f"anullsrc=r={rate}:cl=stereo",
            "-t", "0.25", "-c:v", "libtheora" if ogv else "libx264",
            "-c:a", "libvorbis" if ogv else "aac", "-ac", str(channels), str(path),
        ], check=True)
        return path.read_bytes()


def video_packets(data):
    with av.open(io.BytesIO(data)) as container:
        return [bytes(packet) for packet in container.demux(video=0) if packet.size]


class PakRuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.steam = root / "Steam"
        self.diff = root / "diff.zip"
        self.output = root / "dd_assets.pak"
        self.options = pak.BuildOptions(self.steam, self.diff, self.output, workers=2)
        for name in (*BASE_FILES, "mods/user-mod/project.xml"):
            self.source(name)
        for stem in MOVIES:
            self.source(stem + ".ogv")
        self.write_diff()

    def source(self, name):
        path = self.steam / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")

    def write_diff(self, with_movies=False):
        rows = [f"{name},,7" for name in BASE_FILES if not name.endswith(".png")]
        rows += ["mods/preview_icon.png,mods/preview_icon.dds,7", "fe_flow/texture_pipeline_config.csv,,7"]
        rows += [f"{movie}.mp4,,7" for movie in MOVIES]
        with zipfile.ZipFile(self.diff, "w") as z:
            z.writestr("assets/nx/exefs/main", b"fixture")
            z.writestr(pak.ROMFS + "fe_flow/texture_pipeline_config.csv", b"fixture")
            for prefix in (pak.ROMFS, pak.OVERLAY):
                z.writestr(prefix + "filelist.csv", "\r\n".join(rows))
            if with_movies:
                for stem in MOVIES:
                    z.writestr(pak.ROMFS + stem + ".mp4", movie())
            for slug in ("musketeer", "shieldbreaker", "crimson_court", "color_of_madness", "fires_edge"):
                dlc = runtime_dlc(slug)
                z.writestr(f"assets/nx/aoc/{dlc}/dlc_info.csv", slug + ",")
                for root in ("assets/nx/aoc", "assets/nx/overlay/aoc"):
                    z.writestr(f"{root}/{dlc}/filelist.csv", "base.json,,7\n")
                z.writestr(f"assets/nx/overlay/aoc/{dlc}/patch.json", b"fixture")
            for root in ("assets/nx/aoc", "assets/nx/overlay/aoc"):
                z.writestr(f"{root}/{FIRE}/features/duelist/filelist.csv", "hero.json,,7\n")
                z.writestr(f"{root}/dlc_the_crimson_court/features/crimson_court/filelist.csv",
                           "video/cc_part1.mp4,,7\nvideo/cc_part2.mp4,,7\n")

    def build(self, ffmpeg="fake-encoder", payload=None):
        encoded = movie() if payload is None else payload
        with patch.object(pak, "_find_ffmpeg", return_value=ffmpeg), \
                patch.object(pak, "encode_movie", return_value=encoded), \
                patch.object(pak, "png_bytes_to_dds", return_value=b"converted preview"):
            return pak.build_pak(self.options)

    def test_six_steam_directories_five_supported_dlcs(self):
        for folder in ("445700_musketeer", "702540_shieldbreaker", "580100_crimson_court",
                       "735730_color_of_madness", "9999999_fires_edge", "123_arena_mp"):
            self.source(f"dlc/{folder}/base.json")
        self.source("dlc/9999999_fires_edge/features/duelist/hero.json")
        for i in (1, 2):
            self.source(f"dlc/580100_crimson_court/features/crimson_court/video/cc_part{i}.ogv")
        result = self.build()
        self.assertTrue(result.ok, result)
        self.assertEqual(len(result.manifest["dlcs"]), 5)
        self.assertIn(FIRE, result.manifest["dlcs"])
        self.assertIsNone(runtime_dlc("123_arena_mp"))
        self.assertIsNone(runtime_dlc("backup_fires_edge"))
        self.assertEqual(runtime_dlc("2445510_fires_edge"), FIRE)
        self.assertEqual(runtime_dlc("fires_edge"), FIRE)
        with zipfile.ZipFile(self.output) as z:
            self.assertIn(f"assets/nx/overlay/aoc/{FIRE}/patch.json", z.namelist())
            self.assertNotIn(b"aoc/", z.read(pak.OVERLAY + "filelist.csv"))
            self.assertNotIn(b"features/", z.read(f"assets/nx/aoc/{FIRE}/filelist.csv"))
            self.assertIn(b"hero.json", z.read(f"assets/nx/aoc/{FIRE}/features/duelist/filelist.csv"))
            self.assertFalse(any("arena_mp" in name or "user-mod" in name for name in z.namelist()))
            self.assertEqual(z.read(pak.ROMFS + "mods/preview_icon.dds"), b"converted preview")
            self.assertEqual(z.read(INTRO), movie())

    def test_base_game_only_has_no_dlc_overrides(self):
        self.options.texture_mode = "png"
        result = self.build()
        self.assertTrue(result.ok, result)
        with zipfile.ZipFile(self.output) as z:
            self.assertIn(pak.ROMFS + "mods/preview_icon.png", z.namelist())
            self.assertFalse(any("/aoc/" in name for name in z.namelist()))
        with zipfile.ZipFile(self.output, "a") as z:
            z.writestr(f"assets/nx/overlay/aoc/{FIRE}/patch.json", b"orphan")
        bad = pak.verify_pak(self.output)
        self.assertFalse(bad.ok)
        self.assertIn(f"assets/nx/aoc/{FIRE}/dlc_info.csv", bad.missing_entries)

    def test_missing_file_and_row_cannot_replace_good_pak(self):
        self.output.write_bytes(b"previous")
        (self.steam / "svn_revision.txt").unlink()
        result = self.build()
        self.assertFalse(result.ok)
        self.assertTrue(any("svn_revision.txt" in err for err in result.missing_entries))
        self.assertEqual(self.output.read_bytes(), b"previous")

    def test_missing_encoder_requires_a_base_video(self):
        with self.assertRaisesRegex(ValueError, "FFmpeg"):
            self.build(ffmpeg=None)
        self.assertFalse(self.output.exists())
        self.write_diff(with_movies=True)
        self.assertTrue(self.build(ffmpeg=None).ok)
        with zipfile.ZipFile(self.output) as z:
            self.assertEqual(z.read(INTRO), movie())

    def test_zip64_is_rejected_even_if_all_rows_match(self):
        self.assertTrue(self.build().ok)
        with patch.object(zipfile, "ZIP64_LIMIT", 128), zipfile.ZipFile(self.output, "a") as z:
            z.writestr("assets/nx/extra", b"extra")
        bad = pak.verify_pak(self.output)
        self.assertFalse(bad.ok)
        self.assertIn("ZIP64", bad.runtime_errors[0])

    def test_crc_failure_despite_matching_size(self):
        self.assertTrue(self.build().ok)
        with self.output.open("r+b") as stream:
            data = stream.read()
            stream.seek(data.index(movie()))
            stream.write(b"X")
        bad = pak.verify_pak(self.output)
        self.assertFalse(bad.ok)
        self.assertIn("CRC", bad.runtime_errors[0])
        target = self.output.with_name("fixed.pak")
        self.assertFalse(pak.repair_videos(self.output, target).ok)
        self.assertFalse(target.exists())

    def test_compatible_movies_are_copied_without_an_encoder(self):
        self.assertTrue(self.build().ok)
        target = self.output.with_name("fixed.pak")
        with patch.object(pak, "_find_ffmpeg", return_value=None):
            self.assertTrue(pak.repair_videos(self.output, target).ok)
        self.assertEqual(target.read_bytes(), self.output.read_bytes())

    def test_size_update_preserves_aliases_and_overlay_precedence(self):
        csv = pak.OVERLAY + "filelist.csv"
        rows = b"intro.ogv,video/house_of_ruin.mp4,100\r\nother,,42\r\n"
        replacements = {INTRO: b"payload"}
        self.assertEqual(pak._update_movie_sizes(csv, rows, {INTRO}, replacements),
                         rows.replace(b"100", b"7"))
        entries = {INTRO, pak.OVERLAY + "video/house_of_ruin.mp4"}
        self.assertEqual(pak._update_movie_sizes(csv, rows, entries, replacements), rows)

    def test_ogv_conversion_resamples_and_upmixes(self):
        path = self.steam / "video/house_of_ruin.ogv"
        path.write_bytes(movie(44100, 1, ogv=True))
        data = pak.encode_movie(path, pak._find_ffmpeg())
        self.assertEqual(pak.inspect_movie(io.BytesIO(data)), pak.AudioTrack(48000, 2))

    def test_invalid_movies_cannot_replace_a_good_output(self):
        self.assertTrue(self.build().ok)
        original = self.output.read_bytes()
        for payload, reason in [(movie(44100), "44100"), (movie(48000, 1), "1 ch"), (b"bad", "MP4")]:
            with self.subTest(reason=reason):
                result = self.build(payload=payload)
                self.assertFalse(result.ok)
                self.assertTrue(any(INTRO in err and reason in err for err in result.runtime_errors))
                self.assertEqual(self.output.read_bytes(), original)

    def test_repair_audio_preserves_video_and_repairs_all_scopes(self):
        self.source("dlc/580100_crimson_court/base.json")
        for i in (1, 2):
            self.source(f"dlc/580100_crimson_court/features/crimson_court/video/cc_part{i}.ogv")
        old = movie(44100)
        good = movie()
        # Simulate a 2.0.1 PAK with valid sizes and CRCs, including DLC overlays.
        with patch.object(pak, "inspect_movie", return_value=pak.AudioTrack(48000, 2)), \
                patch.object(pak, "encode_movie", side_effect=lambda path, _: good if path.stem == "epilog" else old), \
                patch.object(pak, "png_bytes_to_dds", return_value=b"texture"):
            self.assertTrue(pak.build_pak(self.options).ok)
        original = self.output.read_bytes()
        result = pak.verify_pak(self.output)
        self.assertFalse(result.ok)
        self.assertEqual(len(result.runtime_errors), 4)
        self.assertIn("44100", result.runtime_errors[0])
        fixed = self.output.with_name("fixed.pak")
        repaired = pak.repair_videos(self.output, fixed)
        self.assertTrue(repaired.ok, repaired)
        self.assertEqual(self.output.read_bytes(), original)
        self.assertEqual(len(repaired.video_audio), 5)
        self.assertTrue(all(audio.compatible for audio in repaired.video_audio.values()))
        self.assertEqual(repaired.checked_csv_rows, result.checked_csv_rows)
        self.assertEqual(repaired.manifest["dlcs"], result.manifest["dlcs"])
        with zipfile.ZipFile(fixed) as z:
            self.assertEqual(z.read(pak.ROMFS + "video/epilog.mp4"), good)
            self.assertEqual(z.read(pak.ROMFS + "mods/preview_icon.dds"), b"texture")
            self.assertEqual(video_packets(z.read(INTRO)), video_packets(old))
            self.assertEqual(repaired.manifest["total_bytes"], sum(
                i.file_size for i in z.infolist() if i.filename != "assets/nx/pak-manifest.json"))

    def test_repair_preserves_source_and_previous_destination_on_error(self):
        with patch.object(pak, "inspect_movie", return_value=pak.AudioTrack(48000, 2)):
            self.assertTrue(self.build(payload=movie(44100)).ok)
        source = self.output.read_bytes()
        target = self.output.with_name("fixed.pak")
        target.write_bytes(b"previous")
        with self.assertRaisesRegex(ValueError, "different output"):
            pak.repair_videos(self.output, self.output)
        with patch.object(pak, "_find_ffmpeg", return_value=None), self.assertRaisesRegex(ValueError, "FFmpeg"):
            pak.repair_videos(self.output, target)
        with patch.object(pak, "encode_movie", return_value=b"damaged"):
            self.assertFalse(pak.repair_videos(self.output, target).ok)
        self.assertEqual(self.output.read_bytes(), source)
        self.assertEqual(target.read_bytes(), b"previous")

    def test_damaged_manifest_returns_a_failed_report(self):
        self.assertTrue(self.build().ok)
        with self.output.open("r+b") as stream:
            data = stream.read()
            stream.seek(data.index(b"converter_version"))
            stream.write(b"X")
        result = pak.verify_pak(self.output)
        self.assertFalse(result.ok)
        self.assertIn("pak-manifest.json", result.runtime_errors[0])

    def test_duplicate_dlc_aliases_cannot_silently_overwrite(self):
        self.source("dlc/fires_edge/base.json")
        self.source("dlc/1234_fires_edge/base.json")
        with self.assertRaisesRegex(ValueError, "Duplicate Steam DLC"):
            self.build()
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
