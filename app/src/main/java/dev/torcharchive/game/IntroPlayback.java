package dev.torcharchive.game;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.media.MediaCodecList;
import android.media.MediaExtractor;
import android.media.MediaFormat;
import android.os.Build;
import android.os.ParcelFileDescriptor;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/** Pass the launcher's choice to :nx. Probe the current PAK only on request. */
public final class IntroPlayback {
    private static final String SETTINGS = "intro-playback";
    private static final String SKIP = "skip_opening";
    private static final String TRACE = "intro-session.txt";
    private static final String MOVIE = "assets/nx/romfs/video/house_of_ruin.mp4";
    private static final int LIMIT = 128 * 1024 * 1024;
    private static boolean prepared;

    private IntroPlayback() {}

    public static String version(PakMount.PakInfo info) {
        return info.converterVersion.length() <= 16 && info.converterVersion.matches("[0-9]+(?:\\.[0-9]+){1,3}")
                ? info.converterVersion : "未知";
    }

    public static boolean skip(Context context) {
        return context.getSharedPreferences(SETTINGS, Context.MODE_PRIVATE).getBoolean(SKIP, false);
    }

    public static void setSkip(Context context, boolean skip) {
        context.getSharedPreferences(SETTINGS, Context.MODE_PRIVATE).edit().putBoolean(SKIP, skip).apply();
    }

    static void attach(Context context, Intent intent) {
        // SharedPreferences caches do not synchronize across Android processes.
        intent.putExtra(SKIP, skip(context));
    }

    private static native int installSkip(int fd);

    static synchronized boolean prepare(Context context, PakMount.PakInfo info) {
        if (prepared) return true;
        boolean skip = context instanceof Activity activity && activity.getIntent().getBooleanExtra(SKIP, false);
        String header = "api=" + Build.VERSION.SDK_INT + " skip=" + skip
                + " converter=" + version(info) + " files=" + info.fileCount + "\n";
        try (FileOutputStream out = context.openFileOutput(TRACE, Context.MODE_PRIVATE)) {
            out.write(header.getBytes(StandardCharsets.UTF_8));
            if (skip) {
                try (ParcelFileDescriptor trace = ParcelFileDescriptor.dup(out.getFD())) {
                    int result = installSkip(trace.getFd());
                    if (result != 0) {
                        out.write(("bridge.error=" + result + "\n").getBytes(StandardCharsets.UTF_8));
                        return false;
                    }
                } catch (UnsatisfiedLinkError err) {
                    out.write("bridge.missing\n".getBytes(StandardCharsets.UTF_8));
                    return false;
                }
            }
            prepared = true;
        } catch (IOException e) {
            // A failed diagnostic write must not prevent normal playback.
            return !skip || prepared;
        }
        return true;
    }

    public static String report(Context context) {
        File file = new File(context.getFilesDir(), TRACE);
        if (!file.isFile()) return "尚无游戏启动记录。";
        try {
            if (file.length() > 8192) return "诊断记录过长。";
            return new String(Files.readAllBytes(file.toPath()), StandardCharsets.UTF_8).trim();
        } catch (IOException e) {
            return "无法读取播放器记录。";
        }
    }

    /** Independent Android check available even when the game skips playback.
     * Only a bounded copy of the intro is used. Never share the movie itself. */
    public static String probe(Context context) {
        PakMount.PakInfo pak = PakMount.inspect(context);
        if (!pak.ready || "UNPACKED_DIR".equals(pak.mode)) return "请先导入 dd_assets.pak。";
        StringBuilder result = new StringBuilder("当前数据包 · house_of_ruin.mp4\nconverter=")
                .append(version(pak)).append(" files=").append(pak.fileCount).append('\n');
        File temp = null;
        String stage = "open";
        try (ZipFile zip = new ZipFile(pak.path)) {
            ZipEntry entry = zip.getEntry(MOVIE);
            if (entry == null || entry.getSize() <= 0 || entry.getSize() > LIMIT) {
                return result + "视频缺失或超过 128 MiB 检测上限。";
            }
            stage = "copy";
            temp = File.createTempFile("intro-", ".mp4", context.getCacheDir());
            try (InputStream in = zip.getInputStream(entry); FileOutputStream out = new FileOutputStream(temp)) {
                byte[] buf = new byte[65536];
                long copied = 0;
                for (int n; (n = in.read(buf)) != -1;) {
                    copied += n;
                    if (copied > entry.getSize()) throw new IOException();
                    out.write(buf, 0, n);
                }
                if (copied != entry.getSize()) throw new IOException();
            }
            stage = "extractor";
            MediaExtractor extractor = new MediaExtractor();
            try (FileInputStream in = new FileInputStream(temp)) {
                extractor.setDataSource(in.getFD());
                int count = extractor.getTrackCount();
                result.append("tracks=").append(count);
                stage = "codec-list";
                MediaCodecList codecs = new MediaCodecList(MediaCodecList.REGULAR_CODECS);
                for (int i = 0; i < Math.min(count, 4); i++) {
                    MediaFormat format = extractor.getTrackFormat(i);
                    String mime = format.getString(MediaFormat.KEY_MIME);
                    result.append("\ntrack[").append(i).append("] ");
                    if ("video/avc".equals(mime)) {
                        result.append("avc ").append(format.getInteger(MediaFormat.KEY_WIDTH))
                                .append('x').append(format.getInteger(MediaFormat.KEY_HEIGHT));
                    } else if ("audio/mp4a-latm".equals(mime)) {
                        int rate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE);
                        int channels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT);
                        result.append("aac ").append(rate).append("Hz ").append(channels).append("ch");
                        if (rate != 48000 || channels != 2) {
                            result.append("（需要 48 kHz 双声道，请使用转换器 2.0.2 或更新版本修复并重新导入）");
                        }
                    } else {
                        result.append("other");
                        continue;
                    }
                    String decoder = codecs.findDecoderForFormat(format);
                    result.append(" candidate=").append(decoder == null ? "none" : decoder);
                }
            } finally {
                extractor.release();
            }
        } catch (IOException | RuntimeException e) {
            result.append("\n").append(stage).append(" failed: ").append(e.getClass().getSimpleName());
        } finally {
            if (temp != null) temp.delete();
        }
        return result.toString();
    }
}
