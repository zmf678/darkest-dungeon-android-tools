"""Reproduce issue #1 with small synthetic Steam and runtime directories."""

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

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
        for movie in MOVIES:
            self.source(movie + ".ogv")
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
                for movie in MOVIES:
                    z.writestr(pak.ROMFS + movie + ".mp4", b"base mp4")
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

    def build(self, ffmpeg="fake-encoder"):
        with patch.object(pak, "_find_ffmpeg", return_value=ffmpeg), \
                patch.object(pak, "_ffmpeg_ogv_to_mp4", return_value=b"encoded video"), \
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
            self.assertEqual(z.read(pak.ROMFS + "video/house_of_ruin.mp4"), b"encoded video")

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
            self.assertEqual(z.read(pak.ROMFS + "video/house_of_ruin.mp4"), b"base mp4")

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
            stream.seek(data.index(b"encoded video"))
            stream.write(b"X")
        bad = pak.verify_pak(self.output)
        self.assertFalse(bad.ok)
        self.assertIn("CRC", bad.runtime_errors[0])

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
