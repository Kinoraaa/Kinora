using System;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;

namespace Kinora
{
    /// <summary>
    /// Proveedores nuevos sin cambiar el .exe: baja el paquete firmado que sale con cada despliegue
    /// de la web (desktop/publicar.py --proveedores) y lo guarda solo si de verdad funciona aquí.
    /// </summary>
    internal sealed class Providers
    {
        private const long MaxSize = 30L * 1024 * 1024;

        private readonly string site, folder, data, python;
        private readonly long bundled;
        private readonly SemaphoreSlim one = new SemaphoreSlim(1);
        private long rejected;

        public Providers(string home, string data)
        {
            this.data = data;
            site = home + "/motor/";
            folder = Path.Combine(data, "proveedores");
            var own = Parts.Text("proveedores.id").Split(' ');
            bundled = long.Parse(own[0]);
            python = own[1];
        }

        /// <returns>Los más nuevos que haya en el equipo; `parts` si son los que trae el .exe.</returns>
        public string Current(string parts)
        {
            long newest = Newest();
            if (Directory.Exists(folder))
                foreach (var old in Directory.GetFileSystemEntries(folder))
                {
                    if (Number(old) == newest) continue;
                    try { if (Directory.Exists(old)) Directory.Delete(old, true); else File.Delete(old); }
                    catch (Exception) { /* en uso: la próxima vez */ }
                }
            return newest > bundled ? Path.Combine(folder, newest.ToString()) : parts;
        }

        private long Newest()
        {
            if (!Directory.Exists(folder)) return bundled;
            return Directory.GetDirectories(folder).Select(Number).Concat(new[] { bundled }).Max();
        }

        private static long Number(string path)
        {
            long number;
            return long.TryParse(Path.GetFileName(path), out number) ? number : 0;
        }

        /// <returns>La carpeta de unos proveedores más nuevos, ya probados; null si no hay.</returns>
        public async Task<string> Check(string parts)
        {
            await one.WaitAsync();
            try { return await Task.Run(() => Look(parts)); }
            catch (Exception) { return null; /* sin internet, a medias o mal firmados: se intenta luego */ }
            finally { one.Release(); }
        }

        private async Task<string> Look(string parts)
        {
            using (var http = Downloads.Client())
            {
                var about = await Downloads.ReadSigned(http, site + "proveedores.json");
                if (about == null || about["tipo"] != "proveedores" || about["python"] != python) return null;
                long number = long.Parse(about["numero"]);
                if (number <= Newest() || number == rejected) return null;

                Directory.CreateDirectory(folder);
                string zip = Path.Combine(folder, number + ".zip"), half = Path.Combine(folder, "x-" + Guid.NewGuid().ToString("N").Substring(0, 8));
                await Downloads.Save(http, site, about, zip, MaxSize);
                ZipFile.ExtractToDirectory(zip, half);
                File.Delete(zip);
                if (!await Engine.Works(parts, half, data))
                {
                    rejected = number;
                    Directory.Delete(half, true);
                    return null;
                }
                string ready = Path.Combine(folder, number.ToString());
                Directory.Move(half, ready);
                return ready;
            }
        }
    }
}
