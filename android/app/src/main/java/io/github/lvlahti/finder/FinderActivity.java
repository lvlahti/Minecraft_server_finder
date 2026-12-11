package io.github.lvlahti.finder;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebChromeClient;
import android.webkit.WebViewClient;
import androidx.webkit.WebViewAssetLoader;
import androidx.core.content.FileProvider;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.UUID;
import java.util.Arrays;
import java.util.HashSet;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONObject;

public final class FinderActivity extends Activity {
    private static final String APP_HOST = "appassets.androidplatform.net";
    private static final String HOME = "https://" + APP_HOST + "/assets/index.html";
    private static final long FILE_LIMIT = 256L * 1024 * 1024;
    private static final int FILE_REQUEST = 7;
    private static final int INSTALL_SETTINGS = 8;

    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private WebView web;
    private PyObject runtime;
    private CredentialVault vault;
    private PendingFile pending;
    private Integer pendingInstall;
    private volatile boolean closed;

    private record PendingFile(int id, String kind, File outgoing) {}

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        vault = new CredentialVault(getSharedPreferences("operator-credentials", MODE_PRIVATE));
        web = new WebView(this);
        setContentView(web);
        if (Build.VERSION.SDK_INT >= 30) {
            web.setOnApplyWindowInsetsListener((view, insets) -> {
                var bars = insets.getInsets(android.view.WindowInsets.Type.systemBars());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return insets;
            });
        }
        var assets = new WebViewAssetLoader.Builder()
                .addPathHandler("/assets/", new WebViewAssetLoader.AssetsPathHandler(this)).build();
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return true;
            }

            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if ("https".equals(url.getScheme()) && APP_HOST.equals(url.getHost())) {
                    var item = assets.shouldInterceptRequest(url);
                    if (item != null) {
                        return item;
                    }
                }
                return new WebResourceResponse("text/plain", "utf-8", new ByteArrayInputStream(new byte[0]));
            }
        });
        var settings = web.getSettings();
        web.setWebChromeClient(new WebChromeClient());
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setJavaScriptEnabled(true);
        web.addJavascriptInterface(new NativeApi(), "AndroidFinder");
        web.loadUrl(HOME);
    }

    private PyObject backend() {
        if (runtime == null) {
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(getApplicationContext()));
            }
            runtime = Python.getInstance().getModule("mobile").callAttr("create_runtime",
                    getFilesDir().getPath(), BuildConfig.VERSION_NAME);
        }
        return runtime;
    }

    private void reply(int id, String response) {
        runOnUiThread(() -> {
            if (!closed) {
                web.evaluateJavascript("window.finderReply(" + id + "," + JSONObject.quote(response) + ")", null);
            }
        });
    }

    private static String result(String field, Object value) {
        try {
            return new JSONObject().put(field, value).toString();
        } catch (org.json.JSONException invalid) {
            return "{\"error\":\"The application could not return a result.\"}";
        }
    }

    private final class NativeApi {
        @JavascriptInterface public void request(int id, String method, String arguments) {
            worker.execute(() -> {
                try {
                    reply(id, backend().callAttr("dispatch", method, arguments).toJava(String.class));
                } catch (RuntimeException error) {
                    reply(id, result("error", "The Android backend could not complete the request."));
                }
            });
        }

        @JavascriptInterface public String getCredentials(String identity) {
            return vault.read(identity);
        }

        @JavascriptInterface public boolean rememberCredentials(String identity, String secrets) {
            return vault.save(identity, secrets);
        }

        @JavascriptInterface public void copy(String value) {
            runOnUiThread(() -> getSystemService(ClipboardManager.class)
                    .setPrimaryClip(ClipData.newPlainText("Minecraft Server Finder", value)));
        }

        @JavascriptInterface public long memoryBytes() {
            var memory = new android.os.Debug.MemoryInfo();
            android.os.Debug.getMemoryInfo(memory);
            return memory.getTotalPss() * 1024L;
        }

        @JavascriptInterface public void openBedrock(int id, String address) {
            runOnUiThread(() -> {
                try {
                    Uri url = Uri.parse(address);
                    if (!"minecraft".equals(url.getScheme()) || !address.startsWith("minecraft://?addExternalServer=")) {
                        throw new IllegalArgumentException();
                    }
                    startActivity(new Intent(Intent.ACTION_VIEW, url).addCategory(Intent.CATEGORY_BROWSABLE));
                    reply(id, result("value", true));
                } catch (RuntimeException unavailable) {
                    reply(id, result("error", "Install a compatible Minecraft Bedrock app to open this request."));
                }
            });
        }

        @JavascriptInterface public void chooseFile(int id, String kind) {
            runOnUiThread(() -> {
                if (!kind.equals("servers") && !kind.equals("scan") && !kind.equals("icons") && !kind.equals("key") && !kind.equals("png")) {
                    reply(id, result("error", "Unknown file type."));
                    return;
                }
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT).setType(kind.equals("png") ? "image/png" : "*/*")
                        .addCategory(Intent.CATEGORY_OPENABLE);
                pickFile(new PendingFile(id, kind, null), intent);
            });
        }

        @JavascriptInterface public void installUpdate(int id) {
            runOnUiThread(() -> installUpdateInternal(id, true));
        }

        @JavascriptInterface public void saveFile(int id, String path) {
            runOnUiThread(() -> {
                try {
                    File file = new File(path).getCanonicalFile();
                    File directory = new File(getFilesDir(), "exports").getCanonicalFile();
                    if (!directory.equals(file.getParentFile()) || !file.isFile()) {
                        throw new IOException("Unknown export");
                    }
                    Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT)
                            .addCategory(Intent.CATEGORY_OPENABLE)
                            .setType(file.getName().endsWith(".csv") ? "text/csv" : "application/octet-stream")
                            .putExtra(Intent.EXTRA_TITLE, file.getName());
                    pickFile(new PendingFile(id, "export", file), intent);
                } catch (IOException error) {
                    reply(id, result("error", "Create the export again before saving."));
                }
            });
        }
    }

    private static Signature[] signers(PackageInfo info) {
        if (Build.VERSION.SDK_INT >= 28) {
            return info.signingInfo == null ? new Signature[0] : info.signingInfo.getApkContentsSigners();
        }
        return info.signatures == null ? new Signature[0] : info.signatures;
    }

    private static long versionCode(PackageInfo info) {
        return Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode;
    }

    private void installUpdateInternal(int id, boolean canAsk) {
        if (pendingInstall != null) {
            reply(id, result("error", "Finish the open Android installation settings first."));
            return;
        }
        var file = new File(getFilesDir(), "updates/update.apk");
        if (!file.isFile()) {
            reply(id, result("error", "Download the update first."));
            return;
        }
        try {
            var manager = getPackageManager();
            int flags = Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
            var installed = manager.getPackageInfo(getPackageName(), flags);
            var update = manager.getPackageArchiveInfo(file.getAbsolutePath(), flags);
            var current = signers(installed);
            if (update == null || !getPackageName().equals(update.packageName) || versionCode(update) <= versionCode(installed)
                    || current.length == 0 || !new HashSet<>(Arrays.asList(current)).equals(new HashSet<>(Arrays.asList(signers(update))))) {
                reply(id, result("error", "The APK must be a newer Minecraft Server Finder signed by the same publisher."));
                return;
            }
            if (Build.VERSION.SDK_INT >= 26 && !manager.canRequestPackageInstalls()) {
                if (!canAsk) {
                    reply(id, result("error", "Android installation permission was not granted."));
                    return;
                }
                pendingInstall = id;
                startActivityForResult(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + getPackageName())), INSTALL_SETTINGS);
                return;
            }
            var uri = FileProvider.getUriForFile(this, getPackageName() + ".updates", file);
            startActivity(new Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
            reply(id, result("value", true));
        } catch (PackageManager.NameNotFoundException | RuntimeException denied) {
            pendingInstall = null;
            reply(id, result("error", "Android could not start the package installer."));
        }
    }

    private void pickFile(PendingFile request, Intent intent) {
        if (pending != null) {
            reply(request.id(), result("error", "Finish the open file picker first."));
            return;
        }
        pending = request;
        try {
            startActivityForResult(intent, FILE_REQUEST);
        } catch (RuntimeException unavailable) {
            pending = null;
            reply(request.id(), result("error", "The Android document picker is unavailable."));
        }
    }

    @Override protected void onActivityResult(int requestCode, int code, Intent data) {
        super.onActivityResult(requestCode, code, data);
        if (requestCode == INSTALL_SETTINGS && pendingInstall != null) {
            int id = pendingInstall;
            pendingInstall = null;
            installUpdateInternal(id, false);
            return;
        }
        if (requestCode != FILE_REQUEST || pending == null) {
            return;
        }
        var request = pending;
        pending = null;
        Uri uri = data == null ? null : data.getData();
        if (code != RESULT_OK || uri == null) {
            reply(request.id(), result("value", JSONObject.NULL));
            return;
        }
        worker.execute(() -> transferFile(request, uri));
    }

    private void transferFile(PendingFile request, Uri uri) {
        File imported = null;
        try {
            if (request.outgoing() != null) {
                try (var source = new FileInputStream(request.outgoing());
                     var target = getContentResolver().openOutputStream(uri, "wt")) {
                    copy(source, target);
                }
                reply(request.id(), result("value", true));
            } else {
                File directory = new File(getFilesDir(), "imports/" + UUID.randomUUID());
                if (!directory.mkdirs()) {
                    throw new IOException("Import directory unavailable");
                }
                String name = switch (request.kind()) {
                    case "servers" -> "servers.dat";
                    case "scan" -> "scan.fnd";
                    case "icons" -> "client.zip";
                    case "png" -> "server-icon.png";
                    default -> "ssh-key";
                };
                imported = new File(directory, name);
                try (var source = getContentResolver().openInputStream(uri);
                     var target = new FileOutputStream(imported)) {
                    copy(source, target);
                }
                reply(request.id(), result("value", imported.getPath()));
            }
        } catch (IOException | SecurityException error) {
            if (imported != null) {
                imported.delete();
            }
            reply(request.id(), result("error", "Android could not copy the selected file."));
        }
    }

    private static void copy(InputStream source, OutputStream target) throws IOException {
        if (source == null || target == null) {
            throw new IOException("Missing document");
        }
        byte[] buffer = new byte[32 * 1024];
        long total = 0;
        for (int count; (count = source.read(buffer)) != -1; ) {
            total += count;
            if (total > FILE_LIMIT) {
                throw new IOException("Document is too large");
            }
            target.write(buffer, 0, count);
        }
    }

    @Override public void onDestroy() {
        closed = true;
        worker.execute(() -> {
            if (runtime != null) {
                runtime.callAttr("close");
            }
        });
        worker.shutdown();
        web.removeJavascriptInterface("AndroidFinder");
        web.destroy();
        super.onDestroy();
    }
}
