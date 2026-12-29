package dev.torcharchive.game;

import android.app.ActivityManager;
import android.app.ApplicationExitInfo;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.Process;
import android.util.Log;

import java.util.List;

/**
 * Manages the isolated :nx game child process inside the unified launcher APK.
 */
public final class NxProcessControl {
    private static final String TAG = "TorchArchive";
    private static final String SESSION = "torch-nx-session";
    private static final String START_TIME = "started_at";
    public static final String NX_ACTIVITY = "ru.darkest.port.NxActivity";

    private NxProcessControl() {}

    public static boolean isGameRunning(Context context) {
        return findNxPid(context) > 0;
    }

    public static boolean stopGameProcess(Context context) {
        int pid = findNxPid(context);
        if (pid <= 0) return false;
        context.getSharedPreferences(SESSION, Context.MODE_PRIVATE).edit().remove(START_TIME).apply();
        Log.i(TAG, "Stopping :nx process pid=" + pid);
        Process.killProcess(pid);
        long deadline = System.currentTimeMillis() + 650;
        while (System.currentTimeMillis() < deadline) {
            if (findNxPid(context) <= 0) return true;
            try {
                Thread.sleep(40);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
                break;
            }
        }
        return findNxPid(context) <= 0;
    }

    public static void launchGame(Context context) {
        Intent intent = new Intent();
        intent.setClassName(context.getPackageName(), NX_ACTIVITY);
        if (IntroTrial.enabled(context)) IntroTrial.attach(context, intent);
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        long startedAt = System.currentTimeMillis();
        context.startActivity(intent);
        context.getSharedPreferences(SESSION, Context.MODE_PRIVATE).edit().putLong(START_TIME, startedAt).apply();
    }

    public static void restartAndLaunchGame(Context context) {
        stopGameProcess(context);
        launchGame(context);
    }

    /** Only report an abnormal exit of the game started by this launcher. */
    public static String lastExitDetail(Context context) {
        if (Build.VERSION.SDK_INT < 30) return "";
        long since = context.getSharedPreferences(SESSION, Context.MODE_PRIVATE).getLong(START_TIME, 0);
        if (since == 0) return "";
        String pkg = context.getPackageName();
        try {
            ActivityManager am = context.getSystemService(ActivityManager.class);
            if (am == null) return "";
            for (ApplicationExitInfo exit : am.getHistoricalProcessExitReasons(pkg, 0, 10)) {
                if (!(pkg + ":nx").equals(exit.getProcessName()) || exit.getTimestamp() < since) continue;
                return switch (exit.getReason()) {
                    case ApplicationExitInfo.REASON_CRASH_NATIVE -> "原生代码崩溃，状态码 " + exit.getStatus();
                    case ApplicationExitInfo.REASON_CRASH -> "应用异常";
                    case ApplicationExitInfo.REASON_ANR -> "进程无响应";
                    case ApplicationExitInfo.REASON_LOW_MEMORY -> "系统内存不足";
                    case ApplicationExitInfo.REASON_INITIALIZATION_FAILURE -> "初始化失败";
                    case ApplicationExitInfo.REASON_SIGNALED -> "收到系统信号 " + exit.getStatus();
                    case ApplicationExitInfo.REASON_EXIT_SELF -> exit.getStatus() == 0 ? "" : "退出码 " + exit.getStatus();
                    default -> "";
                };
            }
        } catch (RuntimeException unavailable) {
            Log.w(TAG, "Cannot read :nx exit history", unavailable);
        }
        return "";
    }

    private static int findNxPid(Context context) {
        try {
            ActivityManager am = (ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
            if (am == null) return -1;
            String target = context.getPackageName() + ":nx";
            List<ActivityManager.RunningAppProcessInfo> procs = am.getRunningAppProcesses();
            if (procs == null) return -1;
            for (ActivityManager.RunningAppProcessInfo proc : procs) {
                if (target.equals(proc.processName)) {
                    return proc.pid;
                }
            }
        } catch (Throwable ignored) {
        }
        return -1;
    }
}
