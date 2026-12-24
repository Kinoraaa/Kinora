using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace Kinora
{
    /// <summary>
    /// Baja archivos de Kinora. Solo acepta lo que va firmado con su clave (desktop/publicar.py):
    /// aunque alguien lograra subir un archivo al sitio de descargas, la app lo rechazaría.
    /// </summary>
    internal static class Downloads
    {
        public static HttpClient Client()
        {
            // Sin esto, un programa de .NET Framework puede intentar versiones viejas de TLS.
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            var http = new HttpClient { Timeout = TimeSpan.FromMinutes(20) };
            http.DefaultRequestHeaders.Add("User-Agent", "Kinora/" + Application.ProductVersion);
            return http;
        }

        /// <returns>Los datos de una ficha firmada; null si no hay ninguna publicada.</returns>
        public static async Task<Dictionary<string, string>> ReadSigned(HttpClient http, string url)
        {
            string text;
            using (var response = await http.GetAsync(url + "?t=" + DateTime.UtcNow.Ticks))
            {
                if (response.StatusCode == HttpStatusCode.NotFound) return null;
                response.EnsureSuccessStatusCode();
                text = await response.Content.ReadAsStringAsync();
            }
            var json = new JavaScriptSerializer();
            var envelope = json.Deserialize<Dictionary<string, string>>(text);
            if (!Signed(envelope["datos"], envelope["firma"])) throw new InvalidDataException("firma");
            return json.Deserialize<Dictionary<string, string>>(envelope["datos"]);
        }

        /// <summary>Baja el archivo que nombra la ficha y lo deja en `target` solo si es exactamente ese.</summary>
        public static async Task Save(HttpClient http, string site, Dictionary<string, string> data, string target, long maxSize)
        {
            string name = data["archivo"], sha = data["sha256"];
            long size = long.Parse(data["bytes"]);
            if (size <= 0 || size > maxSize || name != Path.GetFileName(name)) throw new InvalidDataException("ficha");
            if (File.Exists(target) && Hash(target) == sha) return;
            string part = Path.ChangeExtension(target, ".parte");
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
                        if ((total += read) > size) throw new InvalidDataException("tamaño");
                        output.Write(buffer, 0, read);
                    }
                }
            }
            if (Hash(part) != sha) { File.Delete(part); throw new InvalidDataException("contenido"); }
            File.Delete(target);
            File.Move(part, target);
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

        public static string Hash(string path)
        {
            using (var sha = SHA256.Create())
            using (var stream = File.OpenRead(path))
                return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
        }
    }
}
