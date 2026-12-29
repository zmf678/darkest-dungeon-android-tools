"""Sanity check the assembled lab APK before it becomes a test download."""
import sys
import zipfile


with zipfile.ZipFile(sys.argv[1]) as apk:
    assert apk.testzip() is None
    assert not any(name.startswith("assets/nx/") for name in apk.namelist())
    native = apk.read("lib/arm64-v8a/libtorcharchive.so")
    for marker in (b"Java_dev_torcharchive_game_IntroTrial_install", b"intro.route=",
                   b"media.observers=", b"decoder.configure.rc=", b"decoder.start.rc="):
        assert marker in native, marker
    dex = b"".join(apk.read(n) for n in apk.namelist() if n.startswith("classes") and n.endswith(".dex"))
    for marker in ("Ldev/torcharchive/game/IntroTrial;", "Lru/darkest/port/NxActivity;",
                   "兼容模式 · 跳过开场 CG", "查看播放器诊断", "检测开场视频", "复制诊断"):
        assert marker.encode() in dex, marker
print("Lab APK contains both launch paths and the player diagnostics.")
