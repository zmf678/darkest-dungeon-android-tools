package dev.torcharchive.game;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.zip.CRC32;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
import java.util.zip.ZipOutputStream;

/** Desktop checks using exactly the preflight class shipped in the launcher. */
public final class PakChecksTest {
    private static final String[] FILES = {
            "exefs/main", "romfs/filelist.csv", "overlay/filelist.csv",
            "romfs/svn_revision.txt", "romfs/fe_flow/fe_flow.layout.darkest",
            "romfs/fe_flow/texture_pipeline_config.csv", "romfs/fonts/fonts.darkest",
            "romfs/audio/master_banks/master_bank.bank", "romfs/video/house_of_ruin.mp4"
    };

    public static void main(String[] args) throws IOException {
        Path tmp = Files.createTempFile("torch-pak-check-", ".pak");
        try {
            fixture(tmp, "", false, false);
            if (check(tmp) != FILES.length) throw new AssertionError("Wrong resource count");
            fixture(tmp, "romfs/svn_revision.txt", false, false);
            reject(tmp, "svn_revision.txt");
            fixture(tmp, "romfs/video/house_of_ruin.mp4", false, false);
            reject(tmp, "house_of_ruin.mp4");
            fixture(tmp, "", true, false);
            reject(tmp, "压缩");
            fixture(tmp, "", false, true);
            reject(tmp, "dlc_the_fire_s_edge/dlc_info.csv");
        } finally {
            Files.deleteIfExists(tmp);
        }
        for (String arg : args) {
            if (arg.startsWith("--reject=")) reject(Path.of(arg.substring(9)), "");
            else System.out.println(arg + " OK (" + check(Path.of(arg)) + " entries)");
        }
        System.out.println("PakChecksTest OK");
    }

    private static void fixture(Path output, String omit, boolean compress, boolean orphan) throws IOException {
        try (ZipOutputStream out = new ZipOutputStream(Files.newOutputStream(output))) {
            // Normal APK entries outside assets/nx/ may be compressed.
            out.putNextEntry(new ZipEntry("classes.dex"));
            out.write(1);
            for (String name : FILES) {
                if (!omit.equals(name)) write(out, name, compress && name.equals("exefs/main"));
            }
            if (orphan) write(out, "overlay/aoc/dlc_the_fire_s_edge/patch.json", false);
        }
    }

    private static void write(ZipOutputStream out, String name, boolean compress) throws IOException {
        ZipEntry entry = new ZipEntry("assets/nx/" + name);
        if (!compress) {
            CRC32 crc = new CRC32();
            crc.update(1);
            entry.setMethod(ZipEntry.STORED);
            entry.setSize(1);
            entry.setCrc(crc.getValue());
        }
        out.putNextEntry(entry);
        out.write(1);
    }

    private static int check(Path path) throws IOException {
        try (ZipFile zip = new ZipFile(path.toFile())) {
            return PakChecks.check(path.toFile(), zip);
        }
    }

    private static void reject(Path path, String reason) throws IOException {
        if (!Files.isRegularFile(path)) throw new AssertionError("Missing fixture: " + path);
        try {
            check(path);
        } catch (IOException expected) {
            if (expected.getMessage().contains(reason)) {
                System.out.println("Rejected: " + expected.getMessage());
                return;
            }
            throw expected;
        }
        throw new AssertionError("Unexpectedly accepted " + path);
    }
}
