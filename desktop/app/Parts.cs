using System;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading.Tasks;

namespace Kinora
{
    /// <summary>
    /// Todo viaja dentro de Kinora.exe. Las librerías se cargan desde la memoria; el motor y el
    /// cargador de WebView2 tienen que ser archivos, así que se dejan en la carpeta de datos una
    /// sola vez por versión.
    /// </summary>
    internal static class Parts
    {
        public static void LoadLibrariesFromExe()
        {
            AppDomain.CurrentDomain.AssemblyResolve += (_, e) =>
            {
                using (var stream = Open(new AssemblyName(e.Name).Name + ".dll"))
                {
                    if (stream == null) return null;
                    var bytes = new MemoryStream();
                    stream.CopyTo(bytes);
                    return Assembly.Load(bytes.ToArray());
                }
            };
        }

        /// <returns>La carpeta con el motor de esta versión.</returns>
        public static Task<string> Unpack(string data)
        {
            return Task.Run(() =>
            {
                string version = Text("partes.id"), home = Path.Combine(data, "partes"), ready = Path.Combine(home, version);
                if (!Directory.Exists(ready))
                {
                    // Primero a una carpeta provisional: si se corta a mitad, no queda una versión incompleta.
                    string half = Path.Combine(home, "x-" + Guid.NewGuid().ToString("N").Substring(0, 8));
                    using (var archive = new ZipArchive(Open("partes.zip"))) archive.ExtractToDirectory(half);
                    Directory.Move(half, ready);
                }
                foreach (var old in Directory.GetDirectories(home))
                {
                    if (old == ready) continue;
                    try { Directory.Delete(old, true); }
                    catch (Exception) { /* en uso: se borra la próxima vez */ }
                }
                return ready;
            });
        }

        public static string Text(string name)
        {
            using (var reader = new StreamReader(Open(name))) return reader.ReadToEnd();
        }

        private static Stream Open(string name) { return Assembly.GetExecutingAssembly().GetManifestResourceStream(name); }
    }
}
