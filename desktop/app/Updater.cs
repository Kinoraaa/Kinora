using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace Kinora
{
    internal enum UpdateResult { Latest, Ready, Failed }

    /// <summary>
    /// Busca versiones nuevas, las baja en segundo plano y cambia el .exe al cerrar la app.
    /// Solo acepta lo que va firmado con la clave de Kinora (desktop/publicar.py): aunque alguien
    /// lograra subir un archivo al sitio de descargas, la app lo rechazaría.
    /// </summary>
    internal sealed class Updater
    {
        private const string Site = "https://app.kinora.com.co/";
        private const long MaxSize = 300L * 1024 * 1024;

        private readonly string folder, manifest = Site + "kinora-windows.json", site = Site;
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
            manifest = site + "kinora-windows.json";
#endif
            // Sin esto, un programa de .NET Framework puede intentar versiones viejas de TLS.
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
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
            using (var http = new HttpClient { Timeout = TimeSpan.FromMinutes(20) })
            {
                http.DefaultRequestHeaders.Add("User-Agent", "Kinora/" + Application.ProductVersion);
                var json = new JavaScriptSerializer();
                string text;
                using (var response = await http.GetAsync(manifest + "?t=" + DateTime.UtcNow.Ticks))
                {
                    if (response.StatusCode == HttpStatusCode.NotFound) return UpdateResult.Latest;
                    response.EnsureSuccessStatusCode();
                    text = await response.Content.ReadAsStringAsync();
                }
                var envelope = json.Deserialize<Dictionary<string, string>>(text);
                if (!Signed(envelope["datos"], envelope["firma"])) return UpdateResult.Failed;

                var data = json.Deserialize<Dictionary<string, string>>(envelope["datos"]);
                string version = data["version"], name = data["archivo"], sha = data["sha256"];
                long size = long.Parse(data["bytes"]);
                if (!IsNewer(version)) return UpdateResult.Latest;
                if (version == Version) return UpdateResult.Ready;
                if (size <= 0 || size > MaxSize || name != Path.GetFileName(name)) return UpdateResult.Failed;

                Directory.CreateDirectory(folder);
                string target = Path.Combine(folder, version + ".exe");
                if (!File.Exists(target) || Hash(target) != sha)
                {
                    string part = Path.Combine(folder, version + ".parte");
                    using (var response = await http.GetAsync(site + Uri.EscapeDataString(name), HttpCompletionOption.ResponseHeadersRead))
                    {
                        response.EnsureSuccessStatusCode();
                        using (var input = await response.Content.ReadAsStreamAsync())
                        using (var output = File.Create(part))
                        {
                            var buffer = new byte[81920];
                            long total = 0;
                            int read;
                            while ((read = await input.ReadAsync(buffer, 0, buffer.Length)) > 0)
                            {
                                if ((total += read) > size) return UpdateResult.Failed;
                                output.Write(buffer, 0, read);
                            }
                        }
                    }
                    if (Hash(part) != sha) { File.Delete(part); return UpdateResult.Failed; }
                    File.Delete(target);
                    File.Move(part, target);
                }
                file = target;
                hash = sha;
                Notes = data["notas"];
                Version = version;
                return UpdateResult.Ready;
            }
        }

        private static bool Signed(string data, string signature)
        {
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("clave-publica.xml"))
            using (var reader = new StreamReader(stream))
            using (var rsa = new RSACryptoServiceProvider())
            {
                rsa.PersistKeyInCsp = false;
                rsa.FromXmlString(reader.ReadToEnd());
                return rsa.VerifyData(Encoding.UTF8.GetBytes(data), "SHA256", Convert.FromBase64String(signature));
            }
        }

        private static string Hash(string path)
        {
            using (var sha = SHA256.Create())
            using (var stream = File.OpenRead(path))
                return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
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
                if (Hash(next) != hash) { File.Delete(next); return false; }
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
