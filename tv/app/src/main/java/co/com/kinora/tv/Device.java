package co.com.kinora.tv;

import android.app.ActivityManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;

import org.json.JSONException;
import org.json.JSONObject;

/**
 * Decide si este televisor busca sus propios videos o los pide al servidor de Kinora. No hay lista
 * de modelos: se mira la memoria antes de empezar y, si en la práctica el motor se cae o tarda
 * demasiado, el televisor pasa al servidor y lo vuelve a intentar en una semana.
 */
final class Device {
    static final String MEMORY = "memoria", CRASHES = "fallos", SLOW = "lento";
    /** El motor y el navegador juntos necesitan unos 600 MB; el sistema de una TV, casi otro tanto. */
    private static final long MIN_MEMORY = 1200L * 1024 * 1024;
    private static final long RETRY = 7L * 24 * 60 * 60 * 1000;
    private static final int MAX_TIMEOUTS = 3;

    private Device() { }

    static SharedPreferences store(Context context) {
        return context.getSharedPreferences("kinora", Context.MODE_PRIVATE);
    }

    static long memory(Context context) {
        ActivityManager.MemoryInfo info = new ActivityManager.MemoryInfo();
        manager(context).getMemoryInfo(info);
        return info.totalMem;
    }

    /** Por qué este televisor no puede con el motor; null si sí puede. */
    static String limit(Context context, long providers) {
        if (manager(context).isLowRamDevice() || memory(context) < MIN_MEMORY) return MEMORY;
        SharedPreferences store = store(context);
        // Con otra versión de la app o de los proveedores, el fallo puede estar arreglado.
        boolean same = store.getString("limite-de", "").equals(edition(providers));
        boolean recent = System.currentTimeMillis() - store.getLong("limite-fecha", 0) < RETRY;
        return same && recent ? store.getString("limite", null) : null;
    }

    static void remember(Context context, String limit, long providers) {
        store(context).edit().putString("limite", limit).putString("limite-de", edition(providers))
                .putLong("limite-fecha", System.currentTimeMillis()).putInt("tardes", 0).apply();
    }

    /** La página avisa cómo le fue a cada búsqueda. Devuelve true si ya tardó demasiadas veces seguidas. */
    static boolean tooSlow(Context context, boolean onTime) {
        int late = onTime ? 0 : store(context).getInt("tardes", 0) + 1;
        store(context).edit().putInt("tardes", late).apply();
        return late >= MAX_TIMEOUTS;
    }

    /** El sistema cerró la página por falta de memoria. Devuelve true si ya pasó dos veces con el motor. */
    static boolean pageLost(Context context) {
        int times = (store(context).getInt("paginas", 0) + 1) % 2;
        store(context).edit().putInt("paginas", times).apply();
        return times == 0;
    }

    static JSONObject describe(Context context, boolean local, String limit, long providers) throws JSONException {
        return new JSONObject().put("local", local).put("limit", limit == null ? JSONObject.NULL : limit)
                .put("model", (Build.MANUFACTURER + " " + Build.MODEL).trim()).put("android", Build.VERSION.RELEASE)
                .put("memory", Math.round(memory(context) / 1e8) / 10.0).put("version", BuildConfig.VERSION_NAME)
                .put("providers", Long.toString(providers));
    }

    private static String edition(long providers) { return BuildConfig.VERSION_NAME + "/" + providers; }

    private static ActivityManager manager(Context context) {
        return (ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
    }
}
