"""Check a thin launcher APK built with the optional intro compatibility mode."""
import sys
import zipfile


with zipfile.ZipFile(sys.argv[1]) as apk:
    assert apk.testzip() is None
    assert not any(name.startswith("assets/nx/") for name in apk.namelist())
    native = apk.read("lib/arm64-v8a/libtorcharchive.so")
    for marker in (b"Java_dev_torcharchive_game_IntroPlayback_installSkip", b"intro.route=",
                   b"glTexImage2D", b"glGetIntegerv"):
        assert marker in native, marker
    assert b"media.observers=" not in native
    resources = apk.read("resources.arsc")
    assert any("兼容模式 · 跳过开场 CG".encode(codec) in resources for codec in ("utf-8", "utf-16le"))
    dex = b"".join(apk.read(n) for n in apk.namelist() if n.startswith("classes") and n.endswith(".dex"))
    for marker in ("Ldev/torcharchive/game/IntroPlayback;", "Lru/darkest/port/NxActivity;",
                   "查看播放器诊断", "检测开场视频", "复制诊断"):
        assert marker.encode() in dex, marker
    assert b"Ldev/torcharchive/game/IntroTrial;" not in dex
print("Launcher contains intro skip and on-demand diagnostics without lab tracing.")
