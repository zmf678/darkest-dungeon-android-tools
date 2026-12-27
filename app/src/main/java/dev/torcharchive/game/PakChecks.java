package dev.torcharchive.game;

import java.io.File;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.util.Enumeration;
import java.util.HashSet;
import java.util.Set;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/** Lightweight checks for the native reader. Never expand the multi-GB archive on Android. */
final class PakChecks {
    private static final String NX = "assets/nx/";
    private static final String AOC = NX + "aoc/";
    private static final String PATCHES = NX + "overlay/aoc/";
    private static final String[] STARTUP_FILES = {
            "exefs/main", "romfs/filelist.csv", "overlay/filelist.csv",
            "romfs/svn_revision.txt", "romfs/fe_flow/fe_flow.layout.darkest",
            "romfs/fe_flow/texture_pipeline_config.csv", "romfs/fonts/fonts.darkest",
            "romfs/audio/master_banks/master_bank.bank", "romfs/video/house_of_ruin.mp4"
    };

    private PakChecks() {}

    static int check(File file, ZipFile zip) throws IOException {
        // java.util.zip can read ZIP64, but nxApk uses 32-bit offsets.
        if (file.length() >= 0xffffffffL || zip.size() >= 0xffff || hasZip64Directory(file, zip)) {
            throw new IOException("游戏无法读取 ZIP64 数据包，请使用 DDS 纹理，将包体控制在 4 GiB 以内。");
        }
        for (String path : STARTUP_FILES) require(zip, NX + path);

        Set<String> dlcs = new HashSet<>();
        int count = 0;
        Enumeration<? extends ZipEntry> entries = zip.entries();
        while (entries.hasMoreElements()) {
            ZipEntry entry = entries.nextElement();
            String name = entry.getName();
            if (entry.isDirectory() || !name.startsWith(NX)) continue;
            if (entry.getMethod() != ZipEntry.STORED) {
                throw new IOException("游戏资源被压缩，无法直读 " + name);
            }
            count++;
            int start = name.startsWith(AOC) ? AOC.length() : name.startsWith(PATCHES) ? PATCHES.length() : -1;
            if (start < 0) continue;
            int end = name.indexOf('/', start);
            if (end > start) dlcs.add(name.substring(start, end));
        }
        for (String dlc : dlcs) {
            require(zip, AOC + dlc + "/dlc_info.csv");
            require(zip, AOC + dlc + "/filelist.csv");
        }
        return count;
    }

    private static boolean hasZip64Directory(File file, ZipFile zip) throws IOException {
        int comment = zip.getComment() == null ? 0 : zip.getComment().getBytes(StandardCharsets.UTF_8).length;
        // The 20-byte ZIP64 locator immediately precedes the 22-byte EOCD.
        long pos = file.length() - comment - 22 - 20;
        if (pos < 0) return false;
        try (RandomAccessFile in = new RandomAccessFile(file, "r")) {
            in.seek(pos);
            return in.readInt() == 0x504b0607;
        }
    }

    private static void require(ZipFile zip, String path) throws IOException {
        ZipEntry entry = zip.getEntry(path);
        if (entry == null || entry.getSize() <= 0) {
            throw new IOException("缺少或为空的游戏资源 " + path.substring(NX.length()));
        }
    }
}
