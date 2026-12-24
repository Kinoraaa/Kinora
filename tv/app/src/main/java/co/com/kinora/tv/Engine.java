package co.com.kinora.tv;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import java.io.File;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.ServerSocket;
import java.net.URL;
import java.security.SecureRandom;

/**
 * Arranca el motor local (EngineService) y lo mantiene vivo mientras dure la app. El puerto y el
 * secreto se eligen antes de arrancar: la web abre enseguida y usa el servidor hasta que esté listo.
 */
final class Engine {
    private static final int MAX_CRASHES = 3;
    private static final long START_LIMIT = 120000;

    private final Context context;
    private final Providers providers;
    private final Handler main = new Handler(Looper.getMainLooper());
    private ServiceConnection connection;
    private File code;
    private int crashes, turn;
    private boolean ready, newer;
    private String limit;

    final int port;
    final String token;

    Engine(Context context, Providers providers) throws IOException {
        this.context = context;
        this.providers = providers;
        limit = Device.limit(context, providers.number());
        try (ServerSocket free = new ServerSocket(0)) {
            port = free.getLocalPort();
        }
        byte[] bytes = new byte[24];
        new SecureRandom().nextBytes(bytes);
        token = Downloads.hex(bytes);
    }

    boolean ready() { return ready; }

    /** Por qué este televisor usa el servidor; null si busca sus propios videos. */
    String limit() { return limit; }

    void start() {
        if (limit != null || connection != null) return;
        int mine = ++turn;
        // Sacar los proveedores la primera vez tarda: fuera del hilo de la pantalla.
        new Thread(() -> {
            File found;
            try {
                found = providers.current();
            } catch (IOException error) {
                Log.w("Kinora", "proveedores: " + error.getMessage());
                return;
            }
            main.post(() -> { if (mine == turn && connection == null) bind(found, mine); });
        }).start();
    }

    private void bind(File found, int mine) {
        code = found;
        newer = false;
        connection = new ServiceConnection() {
            @Override public void onServiceConnected(ComponentName name, IBinder binder) { }
            @Override public void onServiceDisconnected(ComponentName name) { if (mine == turn) crashed(); }
        };
        Intent intent = new Intent(context, EngineService.class).putExtra("code", found.getPath())
                .putExtra("data", new File(context.getFilesDir(), "motor").getPath()).putExtra("port", port).putExtra("token", token);
        if (!context.bindService(intent, connection, Context.BIND_AUTO_CREATE)) return;
        new Thread(() -> watch(mine)).start();
    }

    private void watch(int mine) {
        long begin = SystemClock.elapsedRealtime();
        while (mine == turn && SystemClock.elapsedRealtime() - begin < START_LIMIT) {
            if (alive()) {
                Log.i("Kinora", "motor listo en " + (SystemClock.elapsedRealtime() - begin) + " ms");
                main.post(() -> { if (mine == turn) ready = true; });
                return;
            }
            SystemClock.sleep(500);
        }
        main.post(() -> { if (mine == turn && !ready) giveUp(Device.SLOW); });
    }

    private boolean alive() {
        try {
            HttpURLConnection status = (HttpURLConnection) new URL("http://127.0.0.1:" + port + "/status").openConnection();
            status.setConnectTimeout(1000);
            status.setReadTimeout(5000);
            status.setRequestProperty("X-Kinora-Engine", token);
            status.setRequestProperty("Connection", "close");
            // Sin ser la página de Kinora contesta 403: basta para saber que ya atiende.
            int answer = status.getResponseCode();
            status.disconnect();
            return answer == 200 || answer == 403;
        } catch (IOException error) {
            return false;
        }
    }

    private void crashed() {
        boolean before = ready;
        stop();
        // Con proveedores recién bajados, vuelven los anteriores.
        if (!before) providers.repair(code);
        if (++crashes >= MAX_CRASHES) giveUp(Device.CRASHES);
        else main.postDelayed(this::start, 1000L * crashes);
    }

    /** Este televisor no puede: a partir de aquí todo lo busca el servidor. */
    void giveUp(String reason) {
        stop();
        limit = reason;
        Device.remember(context, reason, providers.number());
        Log.i("Kinora", "motor apagado: " + reason);
    }

    void stop() {
        turn++;
        ready = false;
        if (connection == null) return;
        context.unbindService(connection);
        connection = null;
    }

    /** Busca proveedores nuevos (fuera del hilo de la pantalla). */
    void update() {
        try {
            if (providers.update()) main.post(() -> newer = true);
        } catch (Exception error) {
            Log.i("Kinora", "proveedores sin cambios: " + error.getMessage());
        }
    }

    /** Con la app fuera de la pantalla nadie está viendo un video: es el momento de cambiarlos. */
    void swapIfNewer() {
        if (!newer) return;
        newer = false;
        limit = Device.limit(context, providers.number());
        stop();
        main.postDelayed(this::start, 1500);
    }
}
