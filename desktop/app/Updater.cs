using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace Kinora
{
    internal enum UpdateResult { Latest, Ready, Failed }

    /// <summary>
    /// Busca versiones nuevas, las baja en segundo plano y cambia el .exe al cerrar la app.
    /// Solo acepta lo que va firmado con la clave de Kinora (Downloads.cs).
    /// </summary>
    internal sealed class Updater
    {
        private const string Site = "https://app.kinora.com.co/";
        private const long MaxSize = 300L * 1024 * 1024;

        private readonly string folder, site = Site;
        private readonly SemaphoreSlim one = new SemaphoreSlim(1);
        private string file, hash;

        /// <summary>Versión descargada y comprobada, lista para ponerse; null si no hay.</summary>
        public string Version { get; private set; }
        public string Notes { get; private set; }

        public Updater(string data)
        {
            folder = Path.Combine(data, "actualizacion");
#if PRUEBA
            site = Environment.GetEnvironmentVariable("KINORA_UPDATES") ?? Site;
#endif
        }

        private static string Exe { get { return Application.ExecutablePath; } }

        /// <summary>Quita lo que dejó la actualización anterior.</summary>
        public void CleanUp()
        {
            foreach (var old in new[] { Exe + ".anterior", Exe + ".nueva" })
                try { if (File.Exists(old)) File.Delete(old); } catch (Exception) { /* todavía en uso: la próxima vez */ }
            if (!Directory.Exists(folder)) return;
            foreach (var old in Directory.GetFiles(folder))
                try { if (!IsNewer(Path.GetFileNameWithoutExtension(old))) File.Delete(old); } catch (Exception) { }
        }

        private static bool IsNewer(string version)
        {
            Version found, current;
            return System.Version.TryParse(version, out found) && System.Version.TryParse(Application.ProductVersion, out current) && found > current;
        }

        public async Task<UpdateResult> Check()
        {
            await one.WaitAsync();
            try
            {
                // En otro hilo: comprobar 20 MB no debe trabar la ventana.
                return await Task.Run((Func<Task<UpdateResult>>)Look);
            }
            catch (Exception) { return UpdateResult.Failed; /* sin internet, a medias o mal firmada: se intenta luego */ }
            finally { one.Release(); }
        }

        private async Task<UpdateResult> Look()
        {
            using (var http = Downloads.Client())
            {
                var data = await Downloads.ReadSigned(http, site + "kinora-windows.json");
                if (data == null || !IsNewer(data["version"])) return UpdateResult.Latest;
                string version = data["version"];
                if (version == Version) return UpdateResult.Ready;
                Directory.CreateDirectory(folder);
                string target = Path.Combine(folder, version + ".exe");
                await Downloads.Save(http, site, data, target, MaxSize);
                file = target;
                hash = data["sha256"];
                Notes = data["notas"];
                Version = version;
                return UpdateResult.Ready;
            }
        }

        /// <summary>
        /// Cambia el .exe por el nuevo. Windows no deja borrar un programa abierto, pero sí
        /// cambiarle el nombre; si algo falla, el de antes vuelve a su sitio.
        /// </summary>
        public bool Apply()
        {
            if (Version == null) return false;
            string next = Exe + ".nueva", old = Exe + ".anterior";
            try
            {
                File.Copy(file, next, true);
                // Se comprueba la copia que se va a usar, no la que se bajó hace horas.
                if (Downloads.Hash(next) != hash) { File.Delete(next); return false; }
                if (File.Exists(old)) File.Delete(old);
                string exe = Exe;
                File.Move(exe, old);
                try { File.Move(next, exe); }
                catch (Exception) { File.Move(old, exe); throw; }
                File.SetAttributes(old, FileAttributes.Hidden);
                return true;
            }
            catch (Exception) { return false; }
        }
    }
}
