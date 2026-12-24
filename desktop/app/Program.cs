using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Kinora")]
[assembly: AssemblyProduct("Kinora")]
[assembly: AssemblyCompany("Kinora")]
// La versión sale de desktop/version.txt: la añade build.py.

namespace Kinora
{
    internal static class Program
    {
#if PRUEBA
        private const string Name = "KinoraDesktopPrueba";
#else
        private const string Name = "KinoraDesktop";
#endif

        [STAThread]
        private static void Main(string[] args)
        {
            WaitForPrevious(args);
            bool first;
            using (var only = new Mutex(true, Name, out first))
            using (var wake = new EventWaitHandle(false, EventResetMode.AutoReset, Name + ".abrir"))
            {
                if (!first) { wake.Set(); return; }
                Parts.LoadLibrariesFromExe();
                Native.SetCurrentProcessExplicitAppUserModelID("com.kinora.desktop");
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);

                string home = "https://kinora.com.co", folder = "Kinora Desktop";
#if PRUEBA
                home = Environment.GetEnvironmentVariable("KINORA_URL") ?? home;
                folder = "Kinora Desktop Prueba";
#endif
                string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), folder);
                Directory.CreateDirectory(data);
                bool restart = Run(home, data, wake);
                GC.KeepAlive(only);
                if (restart)
                    Process.Start(Application.ExecutablePath, "--tras " + Process.GetCurrentProcess().Id);
            }
        }

        /// <summary>Al reiniciar por una actualización, la nueva espera a que la anterior termine de cerrarse.</summary>
        private static void WaitForPrevious(string[] args)
        {
            int id;
            if (args.Length != 2 || args[0] != "--tras" || !int.TryParse(args[1], out id)) return;
            try { using (var previous = Process.GetProcessById(id)) previous.WaitForExit(15000); }
            catch (ArgumentException) { /* ya se cerró */ }
        }

        // Aparte: al entrar aquí .NET ya busca WebView2, y para entonces debe saber que está en el .exe.
        [MethodImpl(MethodImplOptions.NoInlining)]
        private static bool Run(string home, string data, WaitHandle wake)
        {
            var updater = new Updater(data);
            updater.CleanUp();
            bool restart;
            using (var engine = new Engine(Path.Combine(data, "motor")))
            using (var window = new MainWindow(home, data, engine, updater, new Providers(home, data)))
            {
                Directory.CreateDirectory(Path.Combine(data, "motor"));
                var parts = Parts.Unpack(data);
                var waiter = ThreadPool.RegisterWaitForSingleObject(wake,
                    delegate { if (window.IsHandleCreated) window.BeginInvoke((Action)window.BringUp); }, null, -1, false);
                window.Shown += async delegate { await window.Open(parts); };
                Application.Run(window);
                waiter.Unregister(null);
                restart = window.RestartWanted;
                if (window.ShuttingDown) return false;
            }
            // Ya sin ventana ni motor. Si no se pidió reiniciar, la nueva queda puesta para la próxima vez.
            bool changed = updater.Apply();
            if (restart && !changed)
                Dialog.Show(null, "No pudimos actualizar Kinora",
                    "Windows no dejó cambiar el archivo de la app. Muévela a otra carpeta, por ejemplo el Escritorio, y vuelve a intentarlo.", "Entendido");
            return restart;
        }
    }
}
