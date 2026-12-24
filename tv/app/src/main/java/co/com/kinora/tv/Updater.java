package co.com.kinora.tv;

import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.os.Build;
import android.util.Log;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

/**
 * Versiones nuevas de la app: baja en segundo plano la que diga la ficha firmada y la ofrece cuando
 * no hay un video en marcha. Android pide la confirmación y además exige que sea la misma firma.
 */
final class Updater {
    private static final String SITE = "https://app.kinora.com.co/";
    private static final long MAX_SIZE = 200L * 1024 * 1024;

    private final MainActivity activity;
    private final File folder;
    private String version, notes;
    private boolean offered;

    Updater(MainActivity activity) {
        this.activity = activity;
        folder = new File(activity.getFilesDir(), "actualizacion");
        File[] old = folder.listFiles();
        if (old != null) for (File file : old) if (!isNewer(file.getName().replace(".apk", ""))) file.delete();
    }

    /** Fuera del hilo de la pantalla. */
    void check() {
        if (BuildConfig.PRUEBA) return;
        try {
            JSONObject data = Downloads.readSigned(activity, SITE + "kinora-tv.json");
            if (data == null || !"tv".equals(data.getString("tipo")) || !isNewer(data.getString("version"))) return;
            String found = data.getString("version");
            folder.mkdirs();
            Downloads.save(SITE, data, new File(folder, found + ".apk"), MAX_SIZE);
            notes = data.optString("notas");
            version = found;
            activity.runOnUiThread(this::offer);
        } catch (Exception error) {
            Log.i("Kinora", "sin versión nueva: " + error.getMessage());
        }
    }

    void offer() {
        if (version == null || offered) return;
        activity.whenIdle(() -> {
            offered = true;
            new AlertDialog.Builder(activity)
                    .setTitle(activity.getString(R.string.version_lista, version))
                    .setMessage(notes.isEmpty() ? activity.getString(R.string.novedades) : notes)
                    .setPositiveButton(R.string.actualizar, (dialog, which) -> new Thread(this::install).start())
                    .setNegativeButton(R.string.luego, null)
                    .show();
        });
    }

    private void install() {
        PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
        File file = new File(folder, version + ".apk");
        try {
            int id = installer.createSession(new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL));
            try (PackageInstaller.Session session = installer.openSession(id)) {
                try (InputStream input = new FileInputStream(file); OutputStream output = session.openWrite("kinora", 0, file.length())) {
                    byte[] buffer = new byte[65536];
                    for (int read; (read = input.read(buffer)) > 0; ) output.write(buffer, 0, read);
                    session.fsync(output);
                }
                int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
                session.commit(PendingIntent.getBroadcast(activity, id, new Intent(activity, Result.class), flags).getIntentSender());
            }
        } catch (IOException | RuntimeException error) {
            Log.w("Kinora", "no se instaló: " + error.getMessage());
            activity.runOnUiThread(() -> Toast.makeText(activity, R.string.no_actualizo, Toast.LENGTH_LONG).show());
        }
    }

    /** Android contesta aquí: primero para pedir permiso a la persona y luego con el resultado. */
    public static final class Result extends BroadcastReceiver {
        @Override
        public void onReceive(Context context, Intent intent) {
            int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
            if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                Intent confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
                if (confirm != null) context.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            } else if (status != PackageInstaller.STATUS_SUCCESS && status != PackageInstaller.STATUS_FAILURE_ABORTED) {
                Toast.makeText(context, R.string.no_actualizo, Toast.LENGTH_LONG).show();
            }
        }
    }

    private static boolean isNewer(String version) {
        if (!version.matches("\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}")) return false;
        String[] mine = BuildConfig.VERSION_NAME.split("\\."), other = version.split("\\.");
        for (int i = 0; i < 3; i++) {
            int difference = Integer.parseInt(other[i]) - Integer.parseInt(mine[i]);
            if (difference != 0) return difference > 0;
        }
        return false;
    }
}
