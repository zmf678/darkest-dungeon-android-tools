# dd-steam-converter

> 返回导航：[工作区总索引](../INDEX.md) · [项目总览](../README.md) · [English README](../README.en.md) · [系统架构](../docs/ARCHITECTURE.md) · [修改器指南](../docs/MODIFIER-GUIDE.md)

> **使用声明**：本工具仅供个人学习与技术研究参考，必须搭配您个人合法购买的正版 Steam《暗黑地牢》本地目录使用。

PC 端《暗黑地牢》Steam 正版资源转换、存档与创意工坊一站式迁移、以及完整内容/存档修改器工具集（无需安装 Android SDK/JDK 即可执行资源转换与修改）。

## 安装依赖

```powershell
pip install -r requirements.txt
```

> **推荐画质增强（可选）**：从 [ARM-software/astc-encoder](https://github.com/ARM-software/astc-encoder/releases) 下载对应平台的 `astcenc-avx2.exe`（或 `astcenc`）放入 `dd-steam-converter/bin/` 或加入系统 `PATH`。转换器会自动发现并优先使用官方 `astcenc` 编码（51–55 dB PSNR，接近无损）；未安装时自动回落至内置 NumPy ASTC 4×4 编码器（41–44 dB PSNR）。

## 启动画面后返回启动器

### 两次 Logo 后、开场视频前退出

如果使用启动器 v2.3.3 和转换器 2.0.1，旧版校验即使显示 `ok=true`，过场音轨也可能不兼容。[Issue #1 的日志](https://github.com/zmf678/darkest-dungeon-android-tools/issues/1#issuecomment-8156161107)显示打开 `house_of_ruin.mp4` 后播放器尚未初始化就开始播放。本地旧包中的开场和旧路视频为 44.1 kHz，运行时要求 48 kHz 双声道。

**保留 v2.3.3 APK 和原包**。更新到转换器 2.0.2，在 `dd-steam-converter` 目录运行以下命令。示例沿用 v2.3.3 的 `dist/rebuilt` 路径，若旧包存放在别处，请替换输入路径。

```powershell
python -m pip install -r requirements.txt
python run.py repair-videos "../dist/rebuilt/dd_assets.pak" --output "../dist/fixed/dd_assets.pak"
```

也可运行 `python run.py gui`，点击「修复旧包过场音频」，选择原包并另存到其他目录。目标盘需留出约一个完整数据包的空间。工具会检查原包，只重编码不兼容的音轨，保留 H.264 画面、贴图和 DLC，并同步更新各层清单。音轨全部兼容时会原样复制。新包通过校验后才会写入目标路径。

确认输出中 `ok` 为 `true`，`video_audio` 中各项均为 `sample_rate: 48000`、`channels: 2`。将 **`dist/fixed/dd_assets.pak`** 传到手机，在启动器的「启动」页重新导入，先不开 Mod 测试开场和主菜单。无需重装 APK 或重新编码贴图。

### 缺少文件或数据包损坏

若校验提示缺失文件、清单错误或 CRC 损坏，请从完整的正版 Steam 目录重新转换。外部数据包与 APK 分开存放，覆盖安装 APK 不能补回缺失的文件。可先在 `dd-steam-converter` 目录单独校验原包。

```powershell
python -m pip install -r requirements.txt
python run.py verify "..\dist\dd_assets.pak"
```

若校验失败，检查 Steam 游戏目录是否完整，然后重新生成并在启动器内导入。转换器先检查临时包，全部通过后才替换目标文件。

```powershell
python run.py detect
python run.py convert --output "..\dist\dd_assets.pak"
```

- `missing_sample` 会列出缺失的文件或清单行。旧转换器可能遗漏 `svn_revision.txt`、`pin`、`steam_appid.txt`、内置模组预览图或过场视频。转换器优先调用系统 FFmpeg，再尝试 `imageio-ffmpeg`。
- `runtime_errors` 会列出视频轨道、ZIP64、重复条目、DLC 清单不一致或 CRC 错误。运行时需要不压缩的 ZIP32 包，建议使用默认 DDS 纹理并将包体控制在 4 GiB 以下。
- `detect` 列出 Steam 目录及其映射。转换器支持 `musketeer`、`crimson_court`、`shieldbreaker`、`color_of_madness` 和 `fires_edge`，可识别不同的数字前缀。当前运行时没有 `arena_mp`，转换时会跳过它。未安装的 DLC 不会留下单独的覆盖文件。

如果新版校验通过后仍然退出，请查看启动页显示的上次异常退出信息。Android 11 以上系统提供记录时，启动器会显示游戏进程的退出类型或状态码，方便反馈。

## 模块结构

| 模块文件 | 用途说明 |
| :--- | :--- |
| [run.py](run.py) | CLI / GUI 统一入口脚本 |
| [steam_detect.py](dd_converter/steam_detect.py) | Windows 注册表与 `libraryfolders.vdf` 扫描（本体、已购 DLC、创意工坊 `262060`、`userdata`） |
| [dson.py](dd_converter/dson.py) | 无损二进制 DSON（`0x0000B101`）解析/序列化与 Red Hook 哈希 `dd_hash()` |
| [dds_encoder.py](dd_converter/dds_encoder.py) | 双引擎 ASTC 4×4 编码器（优先 ARM `astcenc`，内置 NumPy 向量化编码回落） |
| [pak_builder.py](dd_converter/pak_builder.py) | 生成及逐条校验 `dd_assets.pak`（`ZIP_STORED`、保留 LUT PNG、精确重建清单） |
| [cutscenes.py](dd_converter/cutscenes.py) | 用 FFmpeg 转换或修复过场音轨，用 PyAV 检查 MP4 中的实际轨道 |
| [migration.py](dd_converter/migration.py) | 打包 Steam 存档（`Steam → mod`）与创意工坊 Mod 为 `steam-migration.zip` |
| [adb_push.py](dd_converter/adb_push.py) | ADB 设备发现、安装启动器 APK、推送 `dd_assets.pak` 与 Mod 目录 |
| [apk_bundler.py](dd_converter/apk_bundler.py) | A1 模式：将薄壳 APK 与 `dd_assets.pak` 合并为单 APK 并执行 16 KB 对齐签名 |
| [save_editor.py](dd_converter/save_editor.py) | 完整二进制 DSON 存档修改器（写前自动备份到 `.torch-backups/`） |
| [content_modifier.py](dd_converter/content_modifier.py) | 非破坏性内容规则覆盖 Mod（`torch_content_modifier`）生成器 |
| [cli.py](dd_converter/cli.py) / [gui.py](dd_converter/gui.py) | 命令行调度与余烬主题桌面图形界面 |
| [tests/test_converter.py](tests/test_converter.py) | Python 自动化单元测试与真实存档回归集 |
| [tests/test_pak_runtime.py](tests/test_pak_runtime.py) | 启动资源、DLC 范围及数据包校验回归测试 |

## 常用命令

```powershell
# 1. 自动扫描本机正版 Steam 游戏、DLC、创意工坊与存档
python run.py detect

# 2. 转换生成外置单包 dd_assets.pak（ASTC 4×4 压缩纹理 + 保留 LUT 原图 + 自动重建清单）
python run.py convert --output "..\dist\dd_assets.pak"

# 3. 逐条核验 dd_assets.pak 完整性与字节精确匹配
python run.py verify "..\dist\dd_assets.pak"

# 4. 一站式迁移 Steam 存档（自动 Steam -> mod）与创意工坊 Mod
python run.py migrate --output "..\dist\steam-migration.zip"

# 5. ADB 一键推送到设备
python run.py push --pak "..\dist\dd_assets.pak"

# 6. PC 端完整存档修改器（写前自动备份到 .torch-backups/）
python run.py edit-save "D:\Steam\userdata\...\profile_0" info
python run.py edit-save "D:\Steam\userdata\...\profile_0" max-resources
python run.py edit-save "D:\Steam\userdata\...\profile_0" max-heroes
python run.py edit-save "D:\Steam\userdata\...\profile_0" unlock-buildings
python run.py edit-save "D:\Steam\userdata\...\profile_0" add-trinket --trinket-id ancestors_map --amount 1

# 7. 生成通用游戏内容修改器 Mod（PC Steam 与安卓通用）
python run.py build-mod --stack-mult 10 --free-supplies --trinket-slots 4 --combat-speed 2.0 --crit-mult 2.5 --always-hit --guaranteed-retreat --virtue-chance 100 --stress-scale 0.5 --hero-hp-mult 1.5 --building-discount 50 --zip-out "..\dist\torch_content_modifier.zip"

# 8. 启动桌面 GUI
python run.py gui
```
