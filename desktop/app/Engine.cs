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
        private string root, code;
        private volatile int turn;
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

        /// <param name="python">Carpeta con el Python del .exe.</param>
        /// <param name="code">Carpeta con el motor y sus proveedores (la misma, o una más nueva).</param>
        /// <returns>true cuando ya acepta búsquedas; false si no arrancó (la web usará la VM).</returns>
        public Task<bool> Start(string python, string code)
        {
            root = python;
            this.code = code;
            return Launch(turn);
        }

        /// <summary>Cambia de proveedores. Sigue en el mismo puerto: la página abierta no se entera.</summary>
        public Task<bool> Swap(string newer)
        {
            int mine = ++turn;  // el que se cierra ahora no se cayó: no hay que levantarlo
            Kill();
            code = newer;
            return Launch(mine);
        }

        private async Task<bool> Launch(int mine)
        {
            if (await Run(mine)) return true;
            if (stopped || mine != turn || code == root) return false;
            // Los proveedores bajados no arrancan: se quitan y vuelven los que trae el .exe.
            string broken = code;
            code = root;
            Kill();
            try { Directory.Delete(broken, true); } catch (Exception) { /* en uso: seguirá probando la próxima vez */ }
            return await Run(mine);
        }

        private Task<bool> Run(int mine)
        {
            var ready = new TaskCompletionSource<bool>();
            try
            {
                // El puerto anterior: si se reinicia, la página abierta lo encuentra en el mismo sitio.
                var info = Command(root, code, data, "--with-parent --port " + Port
#if PRUEBA
                    + " --dev"
#endif
                );
                info.RedirectStandardInput = true;
                info.EnvironmentVariables["KINORA_ENGINE_TOKEN"] = Token;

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
                    if (ready.TrySetResult(false)) return;
                    // Ya había arrancado: se cayó a mitad.
                    while (!stopped && mine == turn && restarts < MaxRestarts)
                    {
                        restarts++;
                        await Task.Delay(1000 * restarts);
                        if (stopped || mine != turn || await Launch(mine)) return;
                    }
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

        private static ProcessStartInfo Command(string python, string code, string data, string arguments)
        {
            var info = new ProcessStartInfo(Path.Combine(python, @"python\python.exe"))
            {
                Arguments = "-I -u -X utf8 \"" + Path.Combine(code, @"engine\kinora_engine.pyc") + "\" " + arguments,
                WorkingDirectory = code, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true,
            };
            info.EnvironmentVariables.Clear();
            foreach (var key in EnvKeys)
            {
                var value = Environment.GetEnvironmentVariable(key);
                if (value != null) info.EnvironmentVariables[key] = value;
            }
            info.EnvironmentVariables["KINORA_ENGINE_DATA"] = data;
            return info;
        }

        /// <summary>Carga unos proveedores recién bajados, sin usarlos todavía, para ver si funcionan aquí.</summary>
        public static Task<bool> Works(string python, string code, string data)
        {
            return Task.Run(() =>
            {
                using (var test = new Process { StartInfo = Command(python, code, data, "--probar") })
                {
                    test.OutputDataReceived += delegate { };
                    test.ErrorDataReceived += delegate { };
                    test.Start();
                    test.BeginOutputReadLine();
                    test.BeginErrorReadLine();
                    if (test.WaitForExit(90000)) return test.ExitCode == 0;
                    test.Kill();
                    test.WaitForExit(5000);
                    return false;
                }
            });
        }

        private void Kill()
        {
            try
            {
                if (process == null || process.HasExited) return;
                process.Kill();
                process.WaitForExit(3000);
            }
            catch (Exception) { /* ya estaba cerrado; si no, se cierra solo con la app */ }
        }

        public void Dispose()
        {
            stopped = true;
            Kill();
        }
    }
}
