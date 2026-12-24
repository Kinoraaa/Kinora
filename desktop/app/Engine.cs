using System;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Threading.Tasks;

namespace Kinora
{
    /// <summary>Arranca el motor local (engine/kinora_engine.py) y lo mantiene vivo mientras dure la app.</summary>
    internal sealed class Engine : IDisposable
    {
        private const int MaxRestarts = 5;
        // Solo lo que Python necesita: nada más del entorno de la persona llega al motor.
        private static readonly string[] EnvKeys = { "SystemRoot", "SystemDrive", "windir", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PATH" };
        private static readonly Regex Ready = new Regex(@"\[engine\] listo en 127\.0\.0\.1:(\d+)");

        private readonly string data;
        private string root;
        private Process process;
        private int restarts;
        private volatile bool stopped;

        public readonly string Token;
        public int Port { get; private set; }

        public Engine(string data)
        {
            this.data = data;
            var bytes = new byte[24];
            using (var random = RandomNumberGenerator.Create()) random.GetBytes(bytes);
            Token = BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
        }

        /// <returns>true cuando ya acepta búsquedas; false si no arrancó (la web usará la VM).</returns>
        public Task<bool> Start(string folder)
        {
            root = folder;
            var ready = new TaskCompletionSource<bool>();
            try
            {
                var info = new ProcessStartInfo(Path.Combine(root, @"python\python.exe"))
                {
                    // El puerto anterior: si se reinicia, la página abierta lo encuentra en el mismo sitio.
                    Arguments = "-I -u -X utf8 \"" + Path.Combine(root, @"engine\kinora_engine.pyc") + "\" --with-parent --port " + Port
#if PRUEBA
                        + " --dev"
#endif
                    ,
                    WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                    RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                };
                info.EnvironmentVariables.Clear();
                foreach (var key in EnvKeys)
                {
                    var value = Environment.GetEnvironmentVariable(key);
                    if (value != null) info.EnvironmentVariables[key] = value;
                }
                info.EnvironmentVariables["KINORA_ENGINE_TOKEN"] = Token;
                info.EnvironmentVariables["KINORA_ENGINE_DATA"] = data;

                var started = new Process { StartInfo = info, EnableRaisingEvents = true };
                started.OutputDataReceived += (s, e) =>
                {
                    var match = e.Data == null ? null : Ready.Match(e.Data);
                    if (match == null || !match.Success) return;
                    Port = int.Parse(match.Groups[1].Value);
                    ready.TrySetResult(true);
                };
                started.ErrorDataReceived += (s, e) =>
                {
#if PRUEBA
                    if (e.Data != null) File.AppendAllText(Path.Combine(data, "errores.txt"), e.Data + "\n");
#endif
                };
                started.Exited += async (s, e) =>
                {
                    if (!ready.TrySetResult(false)) { /* ya había arrancado: se cayó a mitad */ }
                    if (stopped || restarts >= MaxRestarts) return;
                    restarts++;
                    await Task.Delay(1000 * restarts);
                    if (!stopped) await Start(root);
                };
                process = started;
                started.Start();
                started.BeginOutputReadLine();
                started.BeginErrorReadLine();
            }
            catch (Exception)
            {
                ready.TrySetResult(false);
            }
            return ready.Task;
        }

        public void Dispose()
        {
            stopped = true;
            try { if (process != null && !process.HasExited) process.Kill(); }
            catch (Exception) { /* ya estaba cerrado; si no, se cierra solo con la app */ }
        }
    }
}
