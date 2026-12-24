using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace Kinora
{
    /// <summary>
    /// La ventana de Kinora: barra propia arriba y la web de siempre debajo, que recibe el
    /// motor local a través de bridge.js. Los cambios de la web llegan solos al desplegar.
    /// </summary>
    internal sealed class MainWindow : BrandForm
    {
        private const int Bar = 40;
        private enum Hot { None, Back, Reload, More, Minimize, Maximize, Close }

        private readonly string home, dataPath;
        private readonly Engine engine;
        private readonly Updater updater;
        private readonly Providers providers;
        private string partsFolder, newProviders;
        private readonly Timer updateTimer = new Timer { Interval = 8000 };
        private string announced;
        private readonly WebView2 web = new WebView2();
        private readonly Timer pulse = new Timer { Interval = 30 };
        private readonly List<Toast> toasts = new List<Toast>();
        private Font brandFont, bodyFont, titleFont;
        private Pill retry;
        private Hot hot, pressed;
        private bool active = true, failed;
        private Rectangle beforeFullScreen, normal;
        private bool wasZoomed, wasIconic;
        private string placementFile { get { return Path.Combine(dataPath, "ventana.txt"); } }

        /// <summary>La persona pidió abrir ya la versión nueva.</summary>
        public bool RestartWanted { get; private set; }
        public bool ShuttingDown { get; private set; }

        public MainWindow(string home, string dataPath, Engine engine, Updater updater, Providers providers)
        {
            this.updater = updater;
            this.providers = providers;
            updateTimer.Tick += async delegate
            {
                // La primera al poco de abrir; después, cada cuatro horas.
                updateTimer.Interval = 4 * 60 * 60 * 1000;
                LookForProviders();
                if (await updater.Check() == UpdateResult.Ready) AnnounceUpdate();
            };
            updateTimer.Start();
            this.home = home;
            this.dataPath = dataPath;
            this.engine = engine;
            CreateHandle();
            MakeFonts();
            MinimumSize = new Size(Px(420), Px(480));
            RestorePlacement();
            web.Visible = false;
            web.DefaultBackgroundColor = Brand.Night;
            web.KeyDown += (s, e) => { if (Shortcut(e.KeyData)) e.Handled = true; };
            Controls.Add(web);
            pulse.Tick += delegate { Invalidate(new Rectangle(0, Height / 2, Width, Px(120))); };
            pulse.Start();
            Layout();
        }

        public override bool Resizable { get { return true; } }

        protected override CreateParams CreateParams
        {
            get
            {
                // Lo justo para acoplarla a los bordes y minimizarla desde la barra de tareas. Con el
                // estilo de barra (WS_CAPTION, WS_SYSMENU) Windows pintaría sus botones sobre los nuestros.
                const int thick = 0x40000, min = 0x20000, max = 0x10000, clip = 0x2000000;
                var p = base.CreateParams;
                p.Style |= thick | min | max | clip;
                return p;
            }
        }

        // ── Web ────────────────────────────────────────────────────────────
        public async Task Open(Task<string> parts)
        {
            try
            {
                string folder = await parts;
                if (IsDisposed) return;
                var engineReady = engine.Start(folder, providers.Current(folder));
                partsFolder = folder;
                CoreWebView2Environment.SetLoaderDllFolderPath(folder);
                // WebRtcHideLocalIpsWithMdns abre un puerto y Windows mostraría su alerta de firewall;
                // LocalNetworkAccessChecks impediría que la web hable con el motor de este equipo.
                string flags = "--disable-features=WebRtcHideLocalIpsWithMdns,LocalNetworkAccessChecks"
                    + " --force-webrtc-ip-handling-policy=default_public_interface_only";
#if PRUEBA
                flags += " --remote-debugging-port=" + (Environment.GetEnvironmentVariable("KINORA_CDP") ?? "9336");
#endif
                var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(dataPath, "web"),
                    new CoreWebView2EnvironmentOptions(flags, "es"));
                await web.EnsureCoreWebView2Async(environment);
                // La web espera al motor lo justo: si no llega, busca en la VM.
                bool ready = await Task.WhenAny(engineReady, Task.Delay(15000)) == engineReady && engineReady.Result;
                await Prepare(web.CoreWebView2, ready);
                web.CoreWebView2.Navigate(home + "/");
            }
            catch (WebView2RuntimeNotFoundException)
            {
                if (Dialog.Show(this, "Falta un componente de Windows",
                    "Kinora usa Microsoft Edge WebView2 para mostrar la página. Instálalo desde el sitio de Microsoft y vuelve a abrir Kinora.",
                    "Descargar de Microsoft", "Cerrar") == 0) OpenOutside("https://go.microsoft.com/fwlink/p/?LinkId=2124703");
                Close();
            }
            catch (ObjectDisposedException) { /* cerraron la ventana mientras cargaba */ }
            catch (Exception error)
            {
                if (IsDisposed) return;
                Dialog.Show(this, "No pudimos abrir Kinora", error.Message, "Cerrar");
                Close();
            }
        }

        private async Task Prepare(CoreWebView2 core, bool engineReady)
        {
            var s = core.Settings;
            s.IsStatusBarEnabled = s.IsBuiltInErrorPageEnabled = s.IsSwipeNavigationEnabled = false;
            s.IsPasswordAutosaveEnabled = s.IsGeneralAutofillEnabled = false;
            s.AreDefaultScriptDialogsEnabled = s.AreBrowserAcceleratorKeysEnabled = false;
            s.AreHostObjectsAllowed = false;
#if !PRUEBA
            s.AreDevToolsEnabled = false;
#endif
            string bridge;
            using (var reader = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("bridge.js")))
                bridge = reader.ReadToEnd();
            string config = engineReady ? "{ port: " + engine.Port + ", token: '" + engine.Token + "' }" : "null";
            await core.AddScriptToExecuteOnDocumentCreatedAsync(bridge.Replace("__HOME__", home).Replace("__ENGINE__", config));

            core.NavigationStarting += (_, e) =>
            {
                if (IsKinora(e.Uri)) return;
                e.Cancel = true;
                Uri uri;
                if (Uri.TryCreate(e.Uri, UriKind.Absolute, out uri) && uri.Host == "www.kinora.com.co" && uri.Scheme == "https")
                    core.Navigate(home + uri.PathAndQuery + uri.Fragment);
                else if (e.IsUserInitiated) OpenOutside(e.Uri);
            };
            core.NewWindowRequested += (_, e) =>
            {
                e.Handled = true;
                if (IsKinora(e.Uri)) core.Navigate(e.Uri);
                else if (e.IsUserInitiated) OpenOutside(e.Uri);
            };
            core.DOMContentLoaded += delegate { if (!failed) ShowWeb(); };
            core.NavigationCompleted += (_, e) =>
            {
                if (e.IsSuccess || e.HttpStatusCode > 0) { failed = false; ShowWeb(); }
                else if (e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled) ShowFailure();
            };
            core.HistoryChanged += delegate { InvalidateBar(); };
            core.SourceChanged += delegate { UseNewProviders(); };
            core.ContainsFullScreenElementChanged += delegate { FullScreen(core.ContainsFullScreenElement); };
            core.PermissionRequested += (_, e) =>
            {
                e.Handled = true;
                e.State = IsKinora(e.Uri) && e.PermissionKind != CoreWebView2PermissionKind.Geolocation
                    ? CoreWebView2PermissionState.Allow : CoreWebView2PermissionState.Deny;
            };
            core.ScriptDialogOpening += OnPageDialog;
            core.ContextMenuRequested += OnPageMenu;
            core.WebMessageReceived += OnPageMessage;
            core.DownloadStarting += OnDownload;
            core.ProcessFailed += (_, e) =>
            {
                if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited) BeginInvoke((Action)core.Reload);
                else if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited) BeginInvoke((Action)Application.Restart);
            };
        }

        private bool IsKinora(string url)
        {
            Uri uri;
            return Uri.TryCreate(url, UriKind.Absolute, out uri) && uri.GetLeftPart(UriPartial.Authority) == home;
        }

        private static void OpenOutside(string url)
        {
            Uri uri;
            if (!Uri.TryCreate(url, UriKind.Absolute, out uri) || uri.Scheme != "https") return;
            try { Process.Start(uri.AbsoluteUri); } catch (Exception) { /* sin navegador predeterminado */ }
        }

        private void ShowWeb()
        {
            pulse.Stop();
            if (retry != null) retry.Visible = false;
            if (!web.Visible) { web.Visible = true; web.Focus(); }
            Invalidate();
        }

        private void ShowFailure()
        {
            failed = true;
            pulse.Stop();
            web.Visible = false;
            if (retry == null)
            {
                retry = new Pill("Reintentar", true, UiScale);
                retry.Click += delegate { Reload(); };
                Controls.Add(retry);
            }
            retry.Visible = true;
            Layout();
            retry.Focus();
            Invalidate();
        }

        private void Reload()
        {
            if (web.CoreWebView2 == null) return;
            if (!failed) { web.CoreWebView2.Reload(); return; }
            failed = false;
            retry.Visible = false;
            pulse.Start();
            Invalidate();
            string source = web.CoreWebView2.Source;
            web.CoreWebView2.Navigate(IsKinora(source) ? source : home + "/");
        }

        private void OnPageDialog(object sender, CoreWebView2ScriptDialogOpeningEventArgs e)
        {
            var wait = e.GetDeferral();
            BeginInvoke((Action)(() =>
            {
                using (wait)
                {
                    if (e.Kind == CoreWebView2ScriptDialogKind.Alert) { Dialog.Show(this, "Kinora", e.Message, "Entendido"); e.Accept(); }
                    else if (e.Kind == CoreWebView2ScriptDialogKind.Prompt)
                    {
                        string text = Dialog.Ask(this, e.Message, e.DefaultText, "Aceptar", "Cancelar");
                        if (text != null) { e.ResultText = text; e.Accept(); }
                    }
                    else if (e.Kind == CoreWebView2ScriptDialogKind.Beforeunload)
                    {
                        if (Dialog.Show(this, "¿Salir de esta página?", "Puede que se pierda lo que no hayas guardado.", "Salir", "Quedarme") == 0) e.Accept();
                    }
                    else if (Dialog.Show(this, "Kinora", e.Message, "Aceptar", "Cancelar") == 0) e.Accept();
                }
            }));
        }

        /// <summary>Clic derecho: cortar, copiar y pegar en los textos; en lo demás, nada.</summary>
        private void OnPageMenu(object sender, CoreWebView2ContextMenuRequestedEventArgs e)
        {
            e.Handled = true;
            var names = new Dictionary<string, string> { { "cut", "Cortar" }, { "copy", "Copiar" }, { "paste", "Pegar" }, { "selectAll", "Seleccionar todo" } };
            var entries = new List<MenuEntry>();
            if (!e.ContextMenuTarget.IsEditable && !e.ContextMenuTarget.HasSelection) return;
            var wait = e.GetDeferral();
            int command = -1;
            foreach (var item in e.MenuItems)
            {
                string text;
                if (!names.TryGetValue(item.Name, out text) || (!item.IsEnabled && !e.ContextMenuTarget.IsEditable)) continue;
                int id = item.CommandId;
                entries.Add(new MenuEntry { Text = text, Keys = item.ShortcutKeyDescription, Enabled = item.IsEnabled, Run = () => { } });
                entries[entries.Count - 1].Run = () => { command = id; };
            }
            if (entries.Count == 0) { wait.Dispose(); return; }
            var menu = new DropMenu(this, entries, Cursor.Position, false);
            // La elección se ejecuta un instante después de cerrar: se responde detrás de ella.
            menu.FormClosed += delegate
            {
                BeginInvoke((Action)(() => BeginInvoke((Action)(() =>
                {
                    web.Focus();
                    if (command >= 0) e.SelectedCommandId = command;
                    wait.Dispose();
                }))));
            };
            menu.Show(this);
        }

        private void OnPageMessage(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            if (!IsKinora(e.Source)) return;
            var json = new JavaScriptSerializer();
            Dictionary<string, object> data;
            try { data = json.DeserializeObject(e.WebMessageAsJson) as Dictionary<string, object>; }
            catch (ArgumentException) { return; }
            if (data == null || !data.ContainsKey("type")) return;
            if ("focus".Equals(data["type"])) { BringUp(); return; }
            if (!"sign-in".Equals(data["type"]) || !data.ContainsKey("id")) return;
            string request = data.ContainsKey("request") ? data["request"] as string : null;
            string code = data.ContainsKey("code") ? data["code"] as string : null;
            bool valid = Regex.IsMatch(request ?? "", @"\A[0-9a-f]{32}\z") && Regex.IsMatch(code ?? "", @"\A[0-9]{6}\z");
            BeginInvoke((Action)(() =>
            {
                bool ok = valid && Dialog.ShowCode(this, "Inicia sesión en Kinora",
                    "Abre el navegador, elige tu cuenta e introduce este código. Úsalo solo en esta app.",
                    code, "Copiar y abrir navegador", "Cancelar");
                if (ok)
                {
                    try { Clipboard.SetText(code); } catch (Exception) { /* otra app lo tiene ocupado */ }
                    OpenOutside(home + "/auth/desktop.html?request=" + request);
                }
                web.CoreWebView2.PostWebMessageAsJson(json.Serialize(new Dictionary<string, object> { { "id", data["id"] }, { "ok", ok } }));
            }));
        }

        // ── Actualizaciones ────────────────────────────────────────────────
        private void AnnounceUpdate()
        {
            // Nunca encima de una película: si está a pantalla completa, espera a que salga.
            if (IsDisposed || FillsScreen || updater.Version == null || announced == updater.Version) return;
            announced = updater.Version;
            var toast = new Toast(this, "Kinora " + updater.Version + " está lista");
            toast.Announce(updater.Notes.Length > 0 ? updater.Notes : "Se instalará sola al cerrar la app.", "Actualizar ahora", RestartToUpdate);
            toasts.Add(toast);
            toast.FormClosed += delegate { toasts.Remove(toast); };
            toast.Show(this);
        }

        private async void LookForProviders()
        {
            if (partsFolder == null) return;
            newProviders = await providers.Check(partsFolder) ?? newProviders;
            UseNewProviders();
        }

        /// <summary>Pone los proveedores recién bajados, pero no a mitad de una película: espera a que salga.</summary>
        private async void UseNewProviders()
        {
            if (newProviders == null || IsDisposed || web.CoreWebView2 == null) return;
            Uri page;
            if (Uri.TryCreate(web.CoreWebView2.Source, UriKind.Absolute, out page)
                && (page.AbsolutePath.EndsWith("/watch") || page.AbsolutePath.StartsWith("/sala/"))) return;
            string folder = newProviders;
            newProviders = null;
            await engine.Swap(folder);
        }

        private void RestartToUpdate() { RestartWanted = true; Close(); }

        private async void LookForUpdates()
        {
            LookForProviders();
            var result = await updater.Check();
            if (IsDisposed) return;
            if (result == UpdateResult.Ready)
            {
                announced = updater.Version;
                if (Dialog.Show(this, "Kinora " + updater.Version + " está lista",
                    updater.Notes.Length > 0 ? updater.Notes : "Ya está descargada. Solo falta reiniciar la app.", "Actualizar ahora", "Al cerrar la app") == 0) RestartToUpdate();
            }
            else if (result == UpdateResult.Latest) Dialog.Show(this, "Kinora está al día", "Ya tienes la última versión, la " + Application.ProductVersion + ".", "Entendido");
            else Dialog.Show(this, "No pudimos buscar actualizaciones", "Revisa tu conexión a internet y vuelve a intentarlo.", "Entendido");
        }

        // ── Descargas ──────────────────────────────────────────────────────
        private void OnDownload(object sender, CoreWebView2DownloadStartingEventArgs e)
        {
            e.Handled = true;
            string from = e.DownloadOperation.Uri;
            // Solo lo que baja Kinora: un anuncio no puede dejar archivos en el equipo.
            if (!IsKinora(from.StartsWith("blob:") ? from.Substring(5) : from)) { e.Cancel = true; return; }
            var operation = e.DownloadOperation;
            string path = e.ResultFilePath;
            foreach (var old in toasts.ToArray()) old.Close();
            var toast = new Toast(this, Path.GetFileName(path));
            toasts.Add(toast);
            toast.FormClosed += delegate { toasts.Remove(toast); };
            Action refresh = () =>
            {
                if (toast.IsDisposed) return;
                if (operation.State == CoreWebView2DownloadState.Completed)
                    toast.Update("Descarga terminada", 1, "Abrir carpeta", () => { Process.Start("explorer.exe", "/select,\"" + path + "\""); toast.Close(); });
                else if (operation.State == CoreWebView2DownloadState.Interrupted)
                    toast.Update(operation.InterruptReason == CoreWebView2DownloadInterruptReason.UserCanceled ? "Descarga cancelada" : "No se pudo descargar", 0, null, null);
                else
                {
                    double got = operation.BytesReceived, total = operation.TotalBytesToReceive.HasValue ? (double)operation.TotalBytesToReceive.Value : 0;
                    string size = (got / 1048576).ToString("0.0") + " MB";
                    toast.Update(total > 0 ? size + " de " + (total / 1048576).ToString("0.0") + " MB" : size, total > 0 ? (float)(got / total) : 0, "Cancelar", operation.Cancel);
                }
            };
            operation.BytesReceivedChanged += delegate { refresh(); };
            operation.StateChanged += delegate { refresh(); };
            refresh();
            toast.Show(this);
        }

        // ── Barra de título ────────────────────────────────────────────────
        private void MakeFonts()
        {
            brandFont = Brand.Font(14, UiScale, true);
            bodyFont = Brand.Font(14, UiScale, false);
            titleFont = Brand.Font(22, UiScale, true);
        }

        private void InvalidateBar() { Invalidate(new Rectangle(0, 0, Width, Px(Bar))); }

        private Rectangle Area(Hot button)
        {
            int size = Px(Bar), left = Px(104);
            switch (button)
            {
                case Hot.Back: return new Rectangle(left, 0, Px(36), size);
                case Hot.Reload: return new Rectangle(left + Px(36), 0, Px(36), size);
                case Hot.More: return new Rectangle(ClientSize.Width - Px(44) * 4 - Px(4), 0, Px(44), size);
                case Hot.Minimize: return new Rectangle(ClientSize.Width - Px(44) * 3 - Px(4), 0, Px(44), size);
                case Hot.Maximize: return new Rectangle(ClientSize.Width - Px(44) * 2 - Px(4), 0, Px(44), size);
                case Hot.Close: return new Rectangle(ClientSize.Width - Px(44) - Px(4), 0, Px(44), size);
                default: return Rectangle.Empty;
            }
        }

        private Hot At(Point p)
        {
            if (FillsScreen) return Hot.None;
            foreach (Hot button in Enum.GetValues(typeof(Hot)))
                if (button != Hot.None && Area(button).Contains(p)) return button;
            return Hot.None;
        }

        private bool CanGoBack { get { return web.CoreWebView2 != null && web.CoreWebView2.CanGoBack; } }

        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            if (!web.Visible) base.OnPaint(e);
            if (!FillsScreen) PaintBar(g);
            if (!web.Visible) PaintSplash(g);
        }

        private void PaintBar(Graphics g)
        {
            var r = new Rectangle(0, 0, ClientSize.Width, Px(Bar));
            if (!g.ClipBounds.IntersectsWith(r) || r.Width < 1) return;
            g.SmoothingMode = SmoothingMode.None;
            using (var brush = new LinearGradientBrush(r, active ? Color.FromArgb(18, 48, 150) : Color.FromArgb(10, 24, 76), Brand.Night, 0f)) g.FillRectangle(brush, r);
            Brand.Smooth(g);
            using (var pen = new Pen(Color.FromArgb(70, 92, 156, 255))) g.DrawLine(pen, 0, r.Bottom - 0.5f, r.Right, r.Bottom - 0.5f);

            int logo = Px(22);
            g.DrawImage(Brand.Logo, Px(13), (r.Height - logo) / 2, logo, logo);
            TextRenderer.DrawText(g, "Kinora", brandFont, new Rectangle(Px(42), 0, Px(62), r.Height - 1), active ? Brand.Text : Brand.Muted,
                TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding);

            foreach (Hot button in Enum.GetValues(typeof(Hot)))
            {
                if (button == Hot.None) continue;
                var area = Area(button);
                bool enabled = button != Hot.Back || CanGoBack;
                if (button == hot && enabled)
                {
                    var bubble = new RectangleF(area.X + Px(4), area.Y + Px(5), area.Width - Px(8), area.Height - Px(11));
                    using (var path = Brand.Round(bubble, Px(9)))
                    using (var brush = new SolidBrush(button == Hot.Close ? Color.FromArgb(pressed == button ? 170 : 230, Brand.Accent)
                        : Color.FromArgb(pressed == button ? 34 : 58, 150, 190, 255))) g.FillPath(brush, path);
                }
                var color = !enabled ? Color.FromArgb(80, 104, 170) : button == hot ? Color.White : active ? Color.FromArgb(214, 224, 255) : Brand.Muted;
                using (var pen = new Pen(color, 1.35f * UiScale) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round })
                    Glyph(g, pen, button, area.X + area.Width / 2f, area.Y + (area.Height - 1) / 2f, UiScale);
            }
        }

        private void Glyph(Graphics g, Pen pen, Hot button, float x, float y, float s)
        {
            float d = 4.8f * s;
            switch (button)
            {
                case Hot.Back:
                    g.DrawLines(pen, new[] { new PointF(x + d / 2, y - d), new PointF(x - d / 2, y), new PointF(x + d / 2, y + d) });
                    break;
                case Hot.Reload:
                    g.DrawArc(pen, x - d, y - d, 2 * d, 2 * d, -40, 290);
                    float ax = x + d * 0.77f, ay = y - d * 0.64f;
                    g.DrawLines(pen, new[] { new PointF(ax + 0.4f * s, ay - 3.4f * s), new PointF(ax, ay), new PointF(ax - 3.4f * s, ay - 0.2f * s) });
                    break;
                case Hot.More:
                    using (var brush = new SolidBrush(pen.Color))
                        for (int i = -1; i <= 1; i++) g.FillEllipse(brush, x + i * 5 * s - 1.4f * s, y - 1.4f * s, 2.8f * s, 2.8f * s);
                    break;
                case Hot.Minimize:
                    g.DrawLine(pen, x - d, y, x + d, y);
                    break;
                case Hot.Maximize:
                    if (Native.IsZoomed(Handle))
                    {
                        using (var path = Brand.Round(new RectangleF(x - d, y - d + 2.4f * s, 2 * d - 2.4f * s, 2 * d - 2.4f * s), 2 * s)) g.DrawPath(pen, path);
                        g.DrawLines(pen, new[] { new PointF(x - d + 3 * s, y - d), new PointF(x + d, y - d), new PointF(x + d, y + d - 3 * s) });
                    }
                    else using (var path = Brand.Round(new RectangleF(x - d, y - d, 2 * d, 2 * d), 2.2f * s)) g.DrawPath(pen, path);
                    break;
                case Hot.Close:
                    g.DrawLine(pen, x - d, y - d, x + d, y + d);
                    g.DrawLine(pen, x - d, y + d, x + d, y - d);
                    break;
            }
        }

        private void PaintSplash(Graphics g)
        {
            int size = Px(96), y = Height / 2 - Px(110);
            g.DrawImage(Brand.Logo, (Width - size) / 2, y, size, size);
            const TextFormatFlags center = TextFormatFlags.HorizontalCenter | TextFormatFlags.NoPrefix;
            if (failed)
            {
                TextRenderer.DrawText(g, "No pudimos abrir Kinora", titleFont, new Rectangle(0, y + Px(112), Width, Px(32)), Brand.Text, center);
                TextRenderer.DrawText(g, "Revisa tu conexión a internet y vuelve a intentarlo.", bodyFont, new Rectangle(0, y + Px(148), Width, Px(24)), Brand.Muted, center);
                return;
            }
            var bar = new RectangleF(Width / 2f - Px(70), y + Px(128), Px(140), Px(4));
            using (var path = Brand.Round(bar, bar.Height / 2))
            using (var brush = new SolidBrush(Color.FromArgb(46, 150, 190, 255))) g.FillPath(brush, path);
            float phase = (float)(0.5 - 0.5 * Math.Cos(Environment.TickCount % 1600 / 1600.0 * 2 * Math.PI));
            var light = new RectangleF(bar.X + (bar.Width - Px(46)) * phase, bar.Y, Px(46), bar.Height);
            using (var path = Brand.Round(light, light.Height / 2))
            using (var brush = new SolidBrush(Brand.Bright)) g.FillPath(brush, path);
        }

        private new void Layout()
        {
            int bar = FillsScreen ? 0 : Px(Bar);
            web.Bounds = new Rectangle(0, bar, ClientSize.Width, Math.Max(0, ClientSize.Height - bar));
            if (retry != null) retry.Location = new Point((Width - retry.Width) / 2, Height / 2 + Px(80));
        }

        protected override void OnResize(EventArgs e)
        {
            base.OnResize(e);
            if (web == null || !IsHandleCreated) return;
            if (Native.IsIconic(Handle)) { wasIconic = true; return; }
            Layout();
            TrackBounds();
            if (!wasIconic) return;
            wasIconic = false;
            // WebView2 vuelve en blanco de estar minimizado hasta que cambia de tamaño.
            BeginInvoke((Action)(() => { web.Height -= 1; Layout(); }));
        }

        /// <summary>Al restaurar, Windows Forms le suma a la ventana un marco que aquí no existe: se le devuelve su tamaño.</summary>
        private void TrackBounds()
        {
            if (!IsHandleCreated || FillsScreen || Native.IsIconic(Handle)) return;
            bool zoomed = Native.IsZoomed(Handle);
            if (wasZoomed && !zoomed)
            {
                var size = normal.Size;
                BeginInvoke((Action)(() => { if (WindowState == FormWindowState.Normal && !FillsScreen) Size = size; }));
            }
            wasZoomed = zoomed;
            if (!zoomed) normal = Bounds;
        }

        protected override void OnActivated(EventArgs e) { active = true; InvalidateBar(); base.OnActivated(e); if (web.Visible) web.Focus(); }
        protected override void OnDeactivate(EventArgs e) { active = false; InvalidateBar(); base.OnDeactivate(e); }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            var next = At(e.Location);
            if (next != hot) { hot = next; InvalidateBar(); }
        }

        protected override void OnMouseLeave(EventArgs e) { hot = pressed = Hot.None; InvalidateBar(); }
        protected override void OnMouseDown(MouseEventArgs e) { if (e.Button == MouseButtons.Left) { pressed = At(e.Location); InvalidateBar(); } }

        protected override void OnMouseUp(MouseEventArgs e)
        {
            var button = pressed;
            pressed = Hot.None;
            InvalidateBar();
            if (button == Hot.None || button != At(e.Location)) return;
            switch (button)
            {
                case Hot.Back: if (CanGoBack) web.CoreWebView2.GoBack(); break;
                case Hot.Reload: Reload(); break;
                case Hot.More: OpenMenu(new Point(Area(Hot.More).Right, Px(Bar) + Px(2)), true); break;
                case Hot.Minimize: WindowState = FormWindowState.Minimized; break;
                case Hot.Maximize: WindowState = Native.IsZoomed(Handle) ? FormWindowState.Normal : FormWindowState.Maximized; break;
                case Hot.Close: Close(); break;
            }
        }

        private void OpenMenu(Point at, bool alignRight)
        {
            new DropMenu(this, new List<MenuEntry>
            {
                new MenuEntry { Text = "Inicio", Run = () => { if (web.CoreWebView2 != null) web.CoreWebView2.Navigate(home + "/"); } },
                new MenuEntry { Text = "Recargar", Keys = "F5", Run = Reload },
                new MenuEntry { Text = "Pantalla completa", Keys = "F11", Run = () => FullScreen(!FillsScreen) },
                new MenuEntry(),
                new MenuEntry { Text = "Buscar actualizaciones", Run = LookForUpdates },
                new MenuEntry { Text = "Acerca de Kinora", Run = About },
                new MenuEntry { Text = "Salir", Run = Close },
            }, PointToScreen(at), alignRight).Show(this);
        }

        private void About()
        {
            Dialog.Show(this, "Kinora " + Application.ProductVersion,
                "Los videos se buscan y se reproducen desde este equipo, así que los sitios de video ven tu dirección IP, igual que "
                + "al entrar a cualquier página. Si algo falla, Kinora usa sus servidores.", "Entendido");
        }

        private bool Shortcut(Keys key)
        {
            switch (key)
            {
                case Keys.F11: FullScreen(!FillsScreen); return true;
                case Keys.F5: case Keys.Control | Keys.R: Reload(); return true;
                case Keys.Alt | Keys.Left: if (CanGoBack) web.CoreWebView2.GoBack(); return true;
                case Keys.Escape:
                    if (!FillsScreen || web.CoreWebView2 == null || web.CoreWebView2.ContainsFullScreenElement) return false;
                    FullScreen(false);
                    return true;
                default: return false;
            }
        }

        protected override bool ProcessCmdKey(ref Message msg, Keys key) { return Shortcut(key) || base.ProcessCmdKey(ref msg, key); }

        // ── Ventana ────────────────────────────────────────────────────────
        private void FullScreen(bool on)
        {
            if (on == FillsScreen) return;
            if (on) beforeFullScreen = Bounds;
            FillsScreen = on;
            var target = on ? Screen.FromHandle(Handle).Bounds : beforeFullScreen;
            foreach (var toast in toasts) toast.Visible = !on;
            Native.SetWindowPos(Handle, IntPtr.Zero, target.X, target.Y, target.Width, target.Height, Native.SWP_NOZORDER | Native.SWP_FRAMECHANGED);
            Layout();
            Reshape();
            Invalidate();
            if (!on) AnnounceUpdate();
        }

        public void BringUp()
        {
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
            Native.SetForegroundWindow(Handle);
        }

        private void RestorePlacement()
        {
            var screen = Screen.PrimaryScreen.WorkingArea;
            var size = new Size(Math.Min(Px(1280), screen.Width), Math.Min(Px(800), screen.Height));
            var bounds = new Rectangle(screen.X + (screen.Width - size.Width) / 2, screen.Y + (screen.Height - size.Height) / 2, size.Width, size.Height);
            bool zoomed = false;
            try
            {
                var v = Array.ConvertAll(File.ReadAllText(placementFile).Split(' '), int.Parse);
                var saved = new Rectangle(v[0], v[1], v[2], v[3]);
                var visible = Rectangle.Intersect(saved, Screen.FromRectangle(saved).WorkingArea);
                if (saved.Width >= MinimumSize.Width && saved.Height >= MinimumSize.Height && visible.Width > Px(200) && visible.Height > Px(120)) bounds = saved;
                zoomed = v[4] == 1;
            }
            catch (Exception) { /* primera vez o archivo dañado: centrada */ }
            Bounds = normal = bounds;
            if (zoomed) WindowState = FormWindowState.Maximized;
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            updateTimer.Stop();
            ShuttingDown = e.CloseReason == CloseReason.WindowsShutDown;
            announced = updater.Version;
            if (FillsScreen) FullScreen(false);
            var b = normal;
            try { File.WriteAllText(placementFile, string.Join(" ", b.X, b.Y, b.Width, b.Height, Native.IsZoomed(Handle) ? 1 : 0)); }
            catch (IOException) { }
            base.OnFormClosing(e);
        }

        protected override void OnMove(EventArgs e)
        {
            base.OnMove(e);
            if (web != null) TrackBounds();
            if (toasts != null) foreach (var toast in toasts) toast.Place();
        }

        protected override unsafe void WndProc(ref Message m)
        {
            switch (m.Msg)
            {
                case Native.WM_NCCALCSIZE:
                    // Todo es nuestro: Windows no reserva sitio para su marco ni su barra.
                    if (m.WParam != IntPtr.Zero)
                    {
                        if (Native.IsZoomed(Handle) && !FillsScreen)
                        {
                            var area = Screen.FromHandle(Handle).WorkingArea;
                            var rect = (Native.RECT*)m.LParam;
                            rect->Left = area.Left; rect->Top = area.Top; rect->Right = area.Right; rect->Bottom = area.Bottom;
                        }
                        m.Result = IntPtr.Zero;
                        return;
                    }
                    break;
                case Native.WM_GETMINMAXINFO:
                    // Sin barra de Windows, "maximizar" taparía la barra de tareas.
                    base.WndProc(ref m);
                    var screen = Screen.FromHandle(Handle);
                    var info = (Native.MINMAXINFO*)m.LParam;
                    info->MaxPosition = new Native.POINT(screen.WorkingArea.X - screen.Bounds.X, screen.WorkingArea.Y - screen.Bounds.Y);
                    info->MaxSize = new Native.POINT(screen.WorkingArea.Width, screen.WorkingArea.Height);
                    return;
                case Native.WM_NCHITTEST:
                    var p = PointToClient(new Point(Native.LoWord(m.LParam), Native.HiWord(m.LParam)));
                    m.Result = (IntPtr)(FillsScreen || p.Y >= Px(Bar) || At(p) != Hot.None ? Native.HTCLIENT
                        : p.Y < Px(3) && !Native.IsZoomed(Handle) ? Native.HTTOP : Native.HTCAPTION);
                    return;
                case Native.WM_NCRBUTTONUP:
                    OpenMenu(PointToClient(Cursor.Position), false);
                    return;
                case Native.WM_DPICHANGED:
                    UiScale = Native.LoWord(m.WParam) / 96f;
                    MakeFonts();
                    MinimumSize = new Size(Px(420), Px(480));
                    var to = (Native.RECT*)m.LParam;
                    Bounds = Rectangle.FromLTRB(to->Left, to->Top, to->Right, to->Bottom);
                    Layout();
                    Invalidate();
                    return;
            }
            base.WndProc(ref m);
            if (m.Msg == Native.WM_WINDOWPOSCHANGED && toasts != null) foreach (var toast in toasts) toast.KeepHalo();
        }
    }
}
