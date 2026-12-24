package co.com.kinora.tv;

import android.content.Context;
import android.util.Base64;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.math.BigInteger;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.PublicKey;
import java.security.Signature;
import java.security.spec.RSAPublicKeySpec;

/**
 * Baja archivos de Kinora. Solo acepta lo que va firmado con su clave, la misma de la app de
 * Windows (desktop/publicar.py): aunque alguien subiera un archivo al sitio, se rechazaría.
 */
final class Downloads {
    private Downloads() { }

    /** Los datos de una ficha firmada; null si no hay ninguna publicada. */
    static JSONObject readSigned(Context context, String url) throws Exception {
        HttpURLConnection connection = open(url + "?t=" + System.currentTimeMillis());
        try {
            if (connection.getResponseCode() == 404) return null;
            if (connection.getResponseCode() != 200) throw new IOException("estado");
            JSONObject envelope = new JSONObject(text(connection.getInputStream(), 64 * 1024));
            String data = envelope.getString("datos");
            Signature check = Signature.getInstance("SHA256withRSA");
            check.initVerify(publicKey(context));
            check.update(data.getBytes(StandardCharsets.UTF_8));
            if (!check.verify(Base64.decode(envelope.getString("firma"), Base64.DEFAULT))) throw new IOException("firma");
            return new JSONObject(data);
        } finally {
            connection.disconnect();
        }
    }

    /** Baja el archivo que nombra la ficha y lo deja en `target` solo si es exactamente ese. */
    static void save(String site, JSONObject data, File target, long maxSize) throws Exception {
        String name = data.getString("archivo"), sha = data.getString("sha256");
        long size = Long.parseLong(data.getString("bytes"));
        if (size <= 0 || size > maxSize || !name.matches("[\\w.-]+")) throw new IOException("ficha");
        if (target.exists() && hash(target).equals(sha)) return;
        File part = new File(target.getPath() + ".parte");
        HttpURLConnection connection = open(site + name);
        try {
            if (connection.getResponseCode() != 200) throw new IOException("estado");
            try (InputStream input = connection.getInputStream(); OutputStream output = new FileOutputStream(part)) {
                byte[] buffer = new byte[65536];
                long total = 0;
                for (int read; (read = input.read(buffer)) > 0; output.write(buffer, 0, read))
                    if ((total += read) > size) throw new IOException("tamaño");
            }
            if (!hash(part).equals(sha)) throw new IOException("contenido");
            target.delete();
            if (!part.renameTo(target)) throw new IOException("disco");
        } finally {
            connection.disconnect();
            part.delete();
        }
    }

    static String hash(File file) throws Exception {
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        try (InputStream input = new FileInputStream(file)) {
            byte[] buffer = new byte[65536];
            for (int read; (read = input.read(buffer)) > 0; ) sha.update(buffer, 0, read);
        }
        return hex(sha.digest());
    }

    static String hex(byte[] bytes) {
        StringBuilder out = new StringBuilder();
        for (byte value : bytes) out.append(String.format("%02x", value));
        return out.toString();
    }

    /** Un archivo de texto de los que van dentro de la app (tv/build_tv.py). */
    static String asset(Context context, String name) throws IOException {
        try (InputStream input = context.getAssets().open(name)) {
            return text(input, 1024 * 1024);
        }
    }

    private static HttpURLConnection open(String url) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(20000);
        connection.setReadTimeout(30000);
        connection.setUseCaches(false);
        connection.setRequestProperty("User-Agent", "KinoraTV/" + BuildConfig.VERSION_NAME);
        return connection;
    }

    private static String text(InputStream input, int max) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        for (int read; (read = input.read(buffer)) > 0; out.write(buffer, 0, read))
            if (out.size() + read > max) throw new IOException("tamaño");
        return out.toString("UTF-8");
    }

    private static PublicKey publicKey(Context context) throws Exception {
        String xml = asset(context, "clave-publica.xml");
        return KeyFactory.getInstance("RSA").generatePublic(new RSAPublicKeySpec(number(xml, "Modulus"), number(xml, "Exponent")));
    }

    private static BigInteger number(String xml, String tag) {
        int from = xml.indexOf("<" + tag + ">") + tag.length() + 2;
        return new BigInteger(1, Base64.decode(xml.substring(from, xml.indexOf("</" + tag + ">")), Base64.DEFAULT));
    }
}
