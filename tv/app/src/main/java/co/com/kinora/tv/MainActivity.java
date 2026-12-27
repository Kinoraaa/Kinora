package co.com.kinora.tv;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.media.AudioManager;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.SystemClock;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.InputDevice;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.SslErrorHandler;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import androidx.webkit.WebSettingsCompat;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.Collections;
import java.util.Set;

/** La web de Kinora a pantalla completa, con el control remoto y el motor local de este televisor. */
public final class MainActivity extends Activity {
    private static final String HOME = BuildConfig.HOME;
    private static final long EXIT_WAIT = 2500, UPDATE_WAIT = 45000, CRASH_WINDOW = 20000;
    private static final int MAX_CRASHES = 5;

    private final Handler main = new Handler(Looper.getMainLooper());
    private FrameLayout root;
    private WebView web;
    private View failure, fullscreen;
    private WebChromeClient.CustomViewCallback fullscreenDone;
    private Engine engine;
    private Updater updater;
    private Providers providers;
    private boolean failed, loaded;
    private long lastBack, lastCrash;
    private int crashes;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        root = new FrameLayout(this);
        setContentView(root);
        hideBars();
        try {
            providers = new Providers(this);
            engine = new Engine(getApplicationContext(), providers);
        } catch (IOException error) {
            Log.w("Kinora", "sin motor: " + error.getMessage());
        }
        updater = new Updater(this);
        if (!openWeb()) return;
        main.postDelayed(() -> new Thread(() -> {
            if (engine != null) engine.update();
            updater.check();
        }).start(), UPDATE_WAIT);
    }

    // ── Web ──────────────────────────────────────────────────────────────

    @SuppressLint("SetJavaScriptEnabled")
    private boolean openWeb() {
        try {
            web = new WebView(this);
        } catch (RuntimeException error) {
            // Hay TV Box que vienen sin navegador del sistema.
            showFailure(getString(R.string.sin_navegador), getString(R.string.cerrar), this::finish);
            return false;
        }
        WebView.setWebContentsDebuggingEnabled(BuildConfig.PRUEBA);
        web.setBackgroundColor(Color.TRANSPARENT);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setUseWideViewPort(true);
        settings.setLoadWithOverviewMode(true);
        settings.setSupportZoom(false);
        settings.setTextZoom(100);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        // Con esto las ventanas emergentes pasan por onCreateWindow, que no abre ninguna.
        settings.setSupportMultipleWindows(true);
        // Sin «Mobile»: los sitios de video no deben tomar la TV por un celular.
        settings.setUserAgentString(settings.getUserAgentString().replace(" Mobile ", " ") + " KinoraTV/" + BuildConfig.VERSION_NAME + " (Android TV)");
        if (WebViewFeature.isFeatureSupported(WebViewFeature.REQUESTED_WITH_HEADER_ALLOW_LIST))
            WebSettingsCompat.setRequestedWithHeaderOriginAllowList(settings, Collections.emptySet());
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true);
        web.setWebViewClient(new Pages());
        web.setWebChromeClient(new Chrome());
        connect();
        root.addView(web, 0, new FrameLayout.LayoutParams(-1, -1));
        web.requestFocus();
        web.loadUrl(HOME + "/");
        return true;
    }

    /** Une la página con la app. Un navegador del sistema muy viejo no puede: la web usa el servidor. */
    private void connect() {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)
                || !WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) return;
        Set<String> kinora = Collections.singleton(HOME);
        try {
            String config = engine == null || engine.limit() != null ? "null"
                    : "{ port: " + engine.port + ", token: '" + engine.token + "' }";
            String script = Downloads.asset(this, "tv.js").replace("__VERSION__", BuildConfig.VERSION_NAME) + "\n"
                    + Downloads.asset(this, "bridge.js").replace("__ENGINE__", config)
                    + "\nif (window === window.top && window.chrome) delete window.chrome.webview;";
            WebViewCompat.addWebMessageListener(web, "kinoraHost", kinora, (view, message, origin, mainFrame, reply) -> {
                if (!mainFrame || message.getData() == null) return;
                try {
                    JSONObject answer = onPage(new JSONObject(message.getData()));
                    if (answer != null) reply.postMessage(answer.toString());
                } catch (JSONException ignored) { /* no es un mensaje nuestro */ }
            });
            WebViewCompat.addDocumentStartJavaScript(web, script.replace("__HOME__", HOME), kinora);
        } catch (IOException error) {
            Log.w("Kinora", "puente: " + error.getMessage());
            return;
        }
        if (engine != null) engine.start();
    }

    private JSONObject onPage(JSONObject message) throws JSONException {
        switch (message.getString("type")) {
            case "press":
                press(message.getString("key"));
                return null;
            case "search":
                if (engine != null && engine.ready() && Device.tooSlow(this, message.getBoolean("onTime"))) engine.giveUp(Device.SLOW);
                return null;
            case "status":
                boolean local = engine != null && engine.ready();
                return Device.describe(this, local, engine == null ? Device.CRASHES : engine.limit(),
                        providers == null ? 0 : providers.number()).put("id", message.getInt("id"));
            default:
                return null;
        }
    }

    private static boolean isKinora(Uri uri) {
        return HOME.equals(uri.getScheme() + "://" + uri.getEncodedAuthority());
    }

    private final class Pages extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            if (!request.isForMainFrame() || isKinora(request.getUrl())) return false;
            Uri uri = request.getUrl();
            if ("https".equals(uri.getScheme()) && "www.kinora.com.co".equals(uri.getHost()))
                view.loadUrl(uri.buildUpon().authority(Uri.parse(HOME).getEncodedAuthority()).build().toString());
            return true;  // nada saca al televisor de Kinora
        }

        @Override
        public void onPageStarted(WebView view, String url, Bitmap icon) { failed = false; }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (!request.isForMainFrame()) return;
            failed = true;
            showFailure(getString(R.string.sin_conexion), getString(R.string.reintentar), () -> {
                String url = view.getUrl();
                view.loadUrl(url != null && isKinora(Uri.parse(url)) ? url : HOME + "/");
            });
        }

        @Override
        public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) { handler.cancel(); }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (failed) return;
            if (failure != null) {
                root.removeView(failure);
                failure = null;
                view.requestFocus();
            }
            if (!loaded) updater.offer();
            loaded = true;
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            // Se acabó la memoria: se abre otra vez sin cerrar la app y, si se repite, sin motor.
            Log.w("Kinora", "la página se cerró; caída: " + detail.didCrash());
            if (engine != null && engine.limit() == null && Device.pageLost(MainActivity.this)) engine.giveUp(Device.MEMORY);
            leaveFullscreen();
            root.removeView(view);
            view.destroy();
            web = null;
            // Un televisor llegó a repetirlo más de cien veces: si no se sostiene abierta, se avisa.
            crashes = SystemClock.elapsedRealtime() - lastCrash < CRASH_WINDOW ? crashes + 1 : 1;
            lastCrash = SystemClock.elapsedRealtime();
            Runnable again = () -> { if (!isDestroyed() && web == null) openWeb(); };
            if (crashes < MAX_CRASHES) main.postDelayed(again, 500);
            else showFailure(getString(R.string.se_cierra), getString(R.string.reintentar), () -> {
                crashes = 0;
                root.removeView(failure);
                failure = null;
                again.run();
            });
            return true;
        }
    }

    private final class Chrome extends WebChromeClient {
        @Override
        public boolean onCreateWindow(WebView view, boolean dialog, boolean gesture, Message result) { return false; }

        @Override
        public void onPermissionRequest(PermissionRequest request) {
            for (String resource : request.getResources())
                if (PermissionRequest.RESOURCE_PROTECTED_MEDIA_ID.equals(resource)) {
                    request.grant(new String[] { resource });
                    return;
                }
            request.deny();
        }

        @Override
        public void onShowCustomView(View view, CustomViewCallback callback) {
            leaveFullscreen();
            fullscreen = view;
            fullscreenDone = callback;
            root.addView(view, new FrameLayout.LayoutParams(-1, -1));
            view.requestFocus();
        }

        @Override
        public void onHideCustomView() { leaveFullscreen(); }

        @Override
        public Bitmap getDefaultVideoPoster() { return Bitmap.createBitmap(1, 1, Bitmap.Config.ARGB_8888); }
    }

    private void leaveFullscreen() {
        if (fullscreen == null) return;
        root.removeView(fullscreen);
        fullscreen = null;
        fullscreenDone.onCustomViewHidden();
        if (web != null) web.requestFocus();
    }

    private void showFailure(String text, String action, Runnable onAction) {
        if (failure != null) root.removeView(failure);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setBackgroundColor(getColor(R.color.fondo));
        TextView label = new TextView(this);
        label.setText(text);
        label.setTextColor(Color.WHITE);
        label.setGravity(Gravity.CENTER);
        label.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
        label.setPadding(80, 0, 80, 40);
        Button button = new Button(this);
        button.setText(action);
        button.setOnClickListener(view -> onAction.run());
        box.addView(label);
        box.addView(button, new LinearLayout.LayoutParams(-2, -2));
        failure = box;
        root.addView(box, new FrameLayout.LayoutParams(-1, -1));
        button.requestFocus();
    }

    // ── Control remoto ───────────────────────────────────────────────────

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        if (web == null || failure != null) return super.dispatchKeyEvent(event);
        boolean down = event.getAction() == KeyEvent.ACTION_DOWN;
        switch (event.getKeyCode()) {
            case KeyEvent.KEYCODE_BACK:
            case KeyEvent.KEYCODE_ESCAPE:
            case KeyEvent.KEYCODE_BUTTON_B:
                if (!down && !event.isCanceled()) back();
                return true;
            // Mandos de juego: el botón A es «OK».
            case KeyEvent.KEYCODE_BUTTON_A:
                return super.dispatchKeyEvent(new KeyEvent(event.getAction(), KeyEvent.KEYCODE_DPAD_CENTER));
            default:
                String key = mediaKey(event.getKeyCode());
                if (key == null) return super.dispatchKeyEvent(event);
                if (down) sendKey(key, null);
                return true;
        }
    }

    /** Nombre que da la web a cada tecla de reproducción o de canal. */
    private static String mediaKey(int code) {
        switch (code) {
            case KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE:
            case KeyEvent.KEYCODE_HEADSETHOOK: return "MediaPlayPause";
            case KeyEvent.KEYCODE_MEDIA_PLAY: return "MediaPlay";
            case KeyEvent.KEYCODE_MEDIA_PAUSE: return "MediaPause";
            case KeyEvent.KEYCODE_MEDIA_STOP: return "MediaStop";
            case KeyEvent.KEYCODE_MEDIA_REWIND:
            case KeyEvent.KEYCODE_MEDIA_SKIP_BACKWARD: return "MediaRewind";
            case KeyEvent.KEYCODE_MEDIA_FAST_FORWARD:
            case KeyEvent.KEYCODE_MEDIA_SKIP_FORWARD: return "MediaFastForward";
            case KeyEvent.KEYCODE_MEDIA_NEXT: return "MediaTrackNext";
            case KeyEvent.KEYCODE_MEDIA_PREVIOUS: return "MediaTrackPrevious";
            case KeyEvent.KEYCODE_CHANNEL_UP: return "ChannelUp";
            case KeyEvent.KEYCODE_CHANNEL_DOWN: return "ChannelDown";
            default: return null;
        }
    }

    private void sendKey(String key, java.util.function.Consumer<Boolean> used) {
        web.evaluateJavascript("!(document.activeElement || document.body).dispatchEvent(new KeyboardEvent('keydown', { key: '"
                + key + "', bubbles: true, cancelable: true }))", value -> { if (used != null) used.accept("true".equals(value)); });
    }

    /** «Atrás» lo resuelve la web; en el inicio, dos veces seguidas cierran la app. */
    private void back() {
        if (!loaded) {
            finish();
            return;
        }
        sendKey("GoBack", used -> {
            if (used) return;
            if (SystemClock.elapsedRealtime() - lastBack < EXIT_WAIT) finish();
            lastBack = SystemClock.elapsedRealtime();
            if (!isFinishing()) Toast.makeText(this, R.string.salir, Toast.LENGTH_SHORT).show();
        });
    }

    /** Teclas que manda el celular: entran igual que las del control del televisor. */
    private void press(String key) {
        AudioManager audio = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        switch (key) {
            case "up": tap(KeyEvent.KEYCODE_DPAD_UP); break;
            case "down": tap(KeyEvent.KEYCODE_DPAD_DOWN); break;
            case "left": tap(KeyEvent.KEYCODE_DPAD_LEFT); break;
            case "right": tap(KeyEvent.KEYCODE_DPAD_RIGHT); break;
            case "ok": tap(KeyEvent.KEYCODE_DPAD_CENTER); break;
            case "back": back(); break;
            case "volup": audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_RAISE, AudioManager.FLAG_SHOW_UI); break;
            case "voldown": audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI); break;
            case "mute": audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_TOGGLE_MUTE, AudioManager.FLAG_SHOW_UI); break;
            default: break;
        }
    }

    private void tap(int code) {
        long now = SystemClock.uptimeMillis();
        for (int action : new int[] { KeyEvent.ACTION_DOWN, KeyEvent.ACTION_UP })
            dispatchKeyEvent(new KeyEvent(now, now, action, code, 0, 0, KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, InputDevice.SOURCE_DPAD));
    }

    // ── Ciclo de vida ────────────────────────────────────────────────────

    @SuppressWarnings("deprecation")
    private void hideBars() {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
    }

    @Override
    public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (focused) hideBars();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.onResume();
    }

    @Override
    protected void onStop() {
        super.onStop();
        if (web != null) {
            web.evaluateJavascript("document.querySelectorAll('video').forEach(video => video.pause())", null);
            web.onPause();
        }
        CookieManager.getInstance().flush();
        if (engine != null) engine.swapIfNewer();
    }

    @Override
    protected void onDestroy() {
        main.removeCallbacksAndMessages(null);
        if (engine != null) engine.stop();
        if (web != null) {
            root.removeView(web);
            web.destroy();
        }
        super.onDestroy();
    }

    /** ¿Hay un video en marcha? Los avisos esperan a que no lo haya. */
    void whenIdle(Runnable action) {
        if (web == null || isFinishing()) return;
        web.evaluateJavascript("[...document.querySelectorAll('video')].some(video => !video.paused && !video.muted)",
                value -> { if (!"true".equals(value) && !isFinishing()) action.run(); });
    }
}
