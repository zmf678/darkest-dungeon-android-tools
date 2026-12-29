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

/** Branch-only lab. Settings belong to the launcher, the trace to the :nx process. */
public final class IntroTrial {
    private static final String SKIP = "skip_opening";
    private static final String TRACE = "intro-trial.txt";
    private static final String MOVIE = "assets/nx/romfs/video/house_of_ruin.mp4";
    private static final int LIMIT = 128 * 1024 * 1024;
    private static Boolean active;

    private IntroTrial() {}

    public static boolean enabled(Context context) {
        return "dev.torcharchive.ddgame.lab".equals(context.getPackageName());
    }

    public static boolean skip(Context context) {
        return context.getSharedPreferences("intro-lab", Context.MODE_PRIVATE).getBoolean(SKIP, true);
    }

    public static void setSkip(Context context, boolean skip) {
        context.getSharedPreferences("intro-lab", Context.MODE_PRIVATE).edit().putBoolean(SKIP, skip).apply();
    }

    static void attach(Context context, Intent intent) {
        // SharedPreferences caches do not synchronize across Android processes.
        intent.putExtra(SKIP, skip(context));
    }

    private static native int install(int fd, boolean skip);

    static synchronized boolean prepare(Context context, PakMount.PakInfo info) {
        if (active != null) return active;
        active = false;
        boolean skip = ((Activity)context).getIntent().getBooleanExtra(SKIP, true);
        String version = info.converterVersion.matches("[0-9.]{1,16}") ? info.converterVersion : "unknown";
        String header = "intro.1 api=" + Build.VERSION.SDK_INT + " skip=" + skip
                + " converter=" + version + " files=" + info.fileCount + "\n";
        try (FileOutputStream out = context.openFileOutput(TRACE, Context.MODE_PRIVATE);
             ParcelFileDescriptor trace = ParcelFileDescriptor.dup(out.getFD())) {
            out.write(header.getBytes(StandardCharsets.UTF_8));
            try {
                int result = install(trace.getFd(), skip);
                active = result == 0;
                if (!active) out.write(("bridge.error=" + result + "\n").getBytes(StandardCharsets.UTF_8));
            } catch (LinkageError err) {
                out.write("bridge.missing\n".getBytes(StandardCharsets.UTF_8));
            }
        } catch (IOException e) {
            return false;
        }
        return active;
    }

    public static String report(Context context) {
        File file = new File(context.getFilesDir(), TRACE);
        if (!file.isFile()) return "尚无游戏进程记录，请先启动一次测试版。";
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
        StringBuilder result = new StringBuilder("Android probe · house_of_ruin.mp4\n");
        File temp = null;
        String stage = "open";
        try (ZipFile zip = new ZipFile(pak.path)) {
            ZipEntry entry = zip.getEntry(MOVIE);
            if (entry == null || entry.getSize() <= 0 || entry.getSize() > LIMIT) {
                return result + "missing or exceeds 128 MiB";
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
                        result.append("aac ").append(format.getInteger(MediaFormat.KEY_SAMPLE_RATE))
                                .append("Hz ").append(format.getInteger(MediaFormat.KEY_CHANNEL_COUNT)).append("ch");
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
