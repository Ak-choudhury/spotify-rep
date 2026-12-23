package uk.akdev.quran;

import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import com.google.androidbrowserhelper.trusted.LauncherActivityMetadata;
import com.google.androidbrowserhelper.trusted.WebViewFallbackActivity;

/**
 * Google's TWA launcher with a safety net. Some phones (Huawei EMUI in particular) silently
 * block the app from waking Chrome's background service, so the launcher waits forever and
 * nothing appears. If Chrome hasn't opened within a few seconds, open the built-in view.
 */
public class LauncherActivity extends com.google.androidbrowserhelper.trusted.LauncherActivity {
    private static final String TAG = "QuranLauncher";
    private static final long CHROME_TIMEOUT_MS = 5000;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private boolean browserShown;

    private final Runnable fallback = new Runnable() {
        @Override public void run() {
            if (browserShown || isFinishing()) return;
            Log.w(TAG, "Chrome did not open in time; using the built-in view");
            try {
                Uri url = getLaunchingUrl();
                Intent i = WebViewFallbackActivity.createLaunchIntent(
                        LauncherActivity.this, url, LauncherActivityMetadata.parse(LauncherActivity.this));
                startActivity(i);
            } catch (Throwable t) {
                Log.e(TAG, "Built-in view failed", t);
            }
            finish();
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (!isFinishing()) handler.postDelayed(fallback, CHROME_TIMEOUT_MS);
    }

    @Override
    protected void onStop() {
        // Chrome's window covering this one means the app opened normally.
        browserShown = true;
        handler.removeCallbacks(fallback);
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacks(fallback);
        super.onDestroy();
    }
}
