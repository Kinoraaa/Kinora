package co.com.kinora.tv;

import android.app.Service;
import android.content.Intent;
import android.os.Binder;
import android.os.IBinder;
import android.os.Process;
import android.util.Log;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

/** El motor en Python, en su propio proceso: si se cae o falta memoria, la pantalla no se cierra. */
public final class EngineService extends Service {
    private boolean started;

    @Override
    public IBinder onBind(Intent intent) {
        if (!started) {
            started = true;
            new Thread(() -> run(intent), "motor").start();
        }
        return new Binder();
    }

    private void run(Intent intent) {
        try {
            Process.setThreadPriority(Process.THREAD_PRIORITY_DEFAULT);
            Python.start(new AndroidPlatform(getApplicationContext()));
            Python.getInstance().getModule("kinora_tv").callAttr("serve", intent.getStringExtra("code"),
                    intent.getStringExtra("data"), intent.getIntExtra("port", 0), intent.getStringExtra("token"), BuildConfig.PRUEBA);
        } catch (Throwable error) {
            Log.w("Kinora", "motor: " + error.getMessage());
        }
        Process.killProcess(Process.myPid());
    }

    @Override
    public void onDestroy() {
        // Python no se puede apagar y volver a encender en el mismo proceso.
        Process.killProcess(Process.myPid());
    }
}
