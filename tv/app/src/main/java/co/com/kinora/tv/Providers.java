package co.com.kinora.tv;

import android.content.Context;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * Proveedores que se actualizan solos, con el mismo sistema de la app de Windows: baja el paquete
 * firmado que sale con cada despliegue de la web (desktop/publicar.py --proveedores). El motor los
 * prueba la primera vez que los usa (kinora_tv.py); si aquí no cargan, vuelven los de antes.
 */
final class Providers {
    private static final long MAX_SIZE = 30L * 1024 * 1024;
    private static final String CHECKED = "probado", REJECTED = "rechazados";

    private final Context context;
    private final File folder;
    private final long bundled;
    private final String python;

    Providers(Context context) throws IOException {
        this.context = context;
        folder = new File(context.getFilesDir(), "proveedores");
        String[] own = Downloads.asset(context, "proveedores.id").trim().split(" ");
        bundled = Long.parseLong(own[0]);
        python = own[1];
    }

    /** Carpeta de los más nuevos que haya en este televisor; los de la app se sacan la primera vez. */
    synchronized File current() throws IOException {
        File newest = folder(newest());
        if (!newest.exists())
            try (InputStream zip = context.getAssets().open("proveedores.zip")) {
                extract(zip, newest);
            }
        // Los de antes se conservan hasta saber que estos funcionan.
        if (new File(newest, CHECKED).exists()) for (File old : list()) if (!old.equals(newest)) delete(old);
        return newest;
    }

    long number() { return newest(); }

    /**
     * El motor no llegó a arrancar con estos. Si son nuevos, no sirven aquí y no se vuelven a bajar.
     * Se borra también lo que Python saca la primera vez: queda a medias si desenchufan el televisor.
     */
    synchronized void repair(File code) {
        long number = number(code);
        if (number > bundled && !new File(code, CHECKED).exists())
            Device.store(context).edit().putLong(REJECTED, number).apply();
        delete(code);
        delete(new File(context.getFilesDir(), "chaquopy"));
        context.deleteSharedPreferences("chaquopy");
    }

    /** Baja unos más nuevos si los hay. Se empiezan a usar la próxima vez que arranque el motor. */
    synchronized boolean update() throws Exception {
        String site = BuildConfig.HOME + "/motor/";
        JSONObject about = Downloads.readSigned(context, site + "proveedores-tv.json");
        if (about == null || !"proveedores-tv".equals(about.getString("tipo")) || !python.equals(about.getString("python"))) return false;
        long number = Long.parseLong(about.getString("numero"));
        if (number <= newest() || number == Device.store(context).getLong(REJECTED, 0)) return false;
        File zip = new File(context.getCacheDir(), "proveedores.zip");
        try {
            Downloads.save(site, about, zip, MAX_SIZE);
            try (InputStream input = new FileInputStream(zip)) {
                extract(input, folder(number));
            }
        } finally {
            zip.delete();
        }
        return true;
    }

    private long newest() {
        long newest = bundled;
        for (File each : list()) newest = Math.max(newest, number(each));
        return newest;
    }

    private File folder(long number) { return new File(folder, Long.toString(number)); }

    private File[] list() {
        File[] all = folder.listFiles();
        return all == null ? new File[0] : all;
    }

    private static long number(File file) {
        return file.getName().matches("\\d{14}") ? Long.parseLong(file.getName()) : 0;
    }

    /** A una carpeta aparte y al final se cambia el nombre: nunca queda una a medias. */
    private void extract(InputStream input, File target) throws IOException {
        File half = new File(folder, "x-" + target.getName());
        delete(half);
        half.mkdirs();
        String root = half.getCanonicalPath() + File.separator;
        ZipInputStream zip = new ZipInputStream(input);
        byte[] buffer = new byte[65536];
        for (ZipEntry entry; (entry = zip.getNextEntry()) != null; ) {
            File file = new File(half, entry.getName());
            if (!file.getCanonicalPath().startsWith(root)) throw new IOException("ruta");
            if (entry.isDirectory()) continue;
            file.getParentFile().mkdirs();
            try (OutputStream output = new FileOutputStream(file)) {
                for (int read; (read = zip.read(buffer)) > 0; ) output.write(buffer, 0, read);
            }
        }
        delete(target);
        if (!half.renameTo(target)) throw new IOException("disco");
    }

    private static void delete(File file) {
        File[] children = file.listFiles();
        if (children != null) for (File child : children) delete(child);
        file.delete();
    }
}
