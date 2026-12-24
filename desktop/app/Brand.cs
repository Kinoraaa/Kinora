using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Reflection;
using System.Windows.Forms;

namespace Kinora
{
    internal static class Brand
    {
        public static readonly Color Night = Color.FromArgb(5, 11, 36), Deep = Color.FromArgb(9, 24, 84),
            Accent = Color.FromArgb(37, 99, 255), Bright = Color.FromArgb(92, 156, 255), Edge = Color.FromArgb(48, 82, 190),
            Text = Color.White, Muted = Color.FromArgb(185, 198, 238);

        public static readonly Icon AppIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        public static readonly Image Logo = LoadLogo();

        private static Image LoadLogo()
        {
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("logo.png"))
                return new Bitmap(stream);
        }

        public static Font Font(float size, float scale, bool bold)
        {
            return new Font(bold ? "Segoe UI Semibold" : "Segoe UI", size * scale, GraphicsUnit.Pixel);
        }

        public static GraphicsPath Round(RectangleF r, float radius)
        {
            var path = new GraphicsPath();
            float d = Math.Max(0.1f, Math.Min(radius * 2, Math.Min(r.Width, r.Height)));
            path.AddArc(r.X, r.Y, d, d, 180, 90);
            path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        public static void Smooth(Graphics g)
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;
        }

        /// <summary>Fondo de Kinora: azul noche con una luz arriba a la izquierda.</summary>
        public static void Backdrop(Graphics g, Rectangle r)
        {
            if (r.Width < 1 || r.Height < 1) return;
            using (var brush = new LinearGradientBrush(r, Deep, Night, 55f)) g.FillRectangle(brush, r);
        }
    }

    /// <summary>Sombra y borde suave de una ventana, y la zona de la que se agarra para cambiar el tamaño.</summary>
    internal sealed class Halo : NativeWindow, IDisposable
    {
        private readonly BrandForm owner;
        private Size painted;
        private float paintedScale;

        public Halo(BrandForm owner)
        {
            this.owner = owner;
            const int layered = 0x80000, tool = 0x80, noActivate = 0x8000000, transparent = 0x20;
            CreateHandle(new CreateParams
            {
                Caption = "", Style = unchecked((int)0x80000000),
                ExStyle = layered | tool | noActivate | (owner.Resizable ? 0 : transparent),
            });
        }

        public void Follow()
        {
            float scale = owner.UiScale;
            int m = (int)(20 * scale);
            var b = owner.Bounds;
            if (!owner.Visible || !owner.Rounded || b.Width < 1)
            {
                Native.SetWindowPos(Handle, IntPtr.Zero, 0, 0, 0, 0, Native.SWP_HIDEWINDOW | Native.SWP_NOACTIVATE
                    | Native.SWP_NOMOVE | Native.SWP_NOSIZE | Native.SWP_NOZORDER);
                return;
            }
            if (painted != b.Size || paintedScale != scale) Paint(b, m, scale);
            // Justo detrás de su ventana, siempre.
            Native.SetWindowPos(Handle, owner.Handle, b.X - m, b.Y - m, 0, 0,
                Native.SWP_NOSIZE | Native.SWP_NOACTIVATE | Native.SWP_SHOWWINDOW | Native.SWP_NOOWNERZORDER);
        }

        private void Paint(Rectangle b, int m, float scale)
        {
            painted = b.Size;
            paintedScale = scale;
            using (var bitmap = new Bitmap(b.Width + 2 * m, b.Height + 2 * m, PixelFormat.Format32bppPArgb))
            {
                using (var g = Graphics.FromImage(bitmap))
                {
                    g.SmoothingMode = SmoothingMode.AntiAlias;
                    g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                    float radius = BrandForm.Radius * scale;
                    for (int d = m; d >= 1; d--)
                    {
                        float near = 1f - (float)d / (m + 1);
                        using (var pen = new Pen(Color.FromArgb((int)(4 + 70 * near * near), 0, 4, 24), 1.6f))
                        using (var path = Brand.Round(new RectangleF(m - d, m - d, b.Width + 2 * d, b.Height + 2 * d), radius + d))
                            g.DrawPath(pen, path);
                    }
                    // El recorte de una ventana no tiene suavizado: este borde queda debajo y lo da.
                    using (var pen = new Pen(Brand.Edge, 4f))
                    using (var path = Brand.Round(new RectangleF(m + 2, m + 2, b.Width - 4, b.Height - 4), radius - 2))
                        g.DrawPath(pen, path);
                }
                IntPtr screen = Native.GetDC(IntPtr.Zero), dc = Native.CreateCompatibleDC(screen);
                IntPtr image = bitmap.GetHbitmap(Color.FromArgb(0)), old = Native.SelectObject(dc, image);
                var pos = new Native.POINT(b.X - m, b.Y - m);
                var size = new Native.POINT(bitmap.Width, bitmap.Height);
                var zero = new Native.POINT(0, 0);
                var blend = new Native.BLENDFUNCTION { Alpha = 255, Format = 1 };
                Native.UpdateLayeredWindow(Handle, screen, ref pos, ref size, dc, ref zero, 0, ref blend, 2);
                Native.SelectObject(dc, old);
                Native.DeleteObject(image);
                Native.DeleteDC(dc);
                Native.ReleaseDC(IntPtr.Zero, screen);
            }
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == Native.WM_NCHITTEST && owner.Resizable)
            {
                var b = owner.Bounds;
                int x = Native.LoWord(m.LParam), y = Native.HiWord(m.LParam), grip = (int)(10 * owner.UiScale), corner = grip * 2;
                if (x < b.Left - grip || x > b.Right + grip || y < b.Top - grip || y > b.Bottom + grip)
                {
                    m.Result = (IntPtr)Native.HTTRANSPARENT;
                    return;
                }
                bool left = x < b.Left + corner, right = x > b.Right - corner, top = y < b.Top + corner, bottom = y > b.Bottom - corner;
                m.Result = (IntPtr)(top && left ? Native.HTTOPLEFT : top && right ? Native.HTTOPRIGHT
                    : bottom && left ? Native.HTBOTTOMLEFT : bottom && right ? Native.HTBOTTOMRIGHT
                    : y < b.Top + 2 ? Native.HTTOP : y > b.Bottom - 2 ? Native.HTBOTTOM
                    : x < b.Left + 2 ? Native.HTLEFT : Native.HTRIGHT);
                return;
            }
            if (m.Msg == Native.WM_MOUSEACTIVATE) { m.Result = (IntPtr)3; return; }
            if (m.Msg == Native.WM_NCLBUTTONDOWN && owner.Resizable)
            {
                int edge = (int)m.WParam - Native.HTLEFT + 1;
                Native.SetForegroundWindow(owner.Handle);
                Native.ReleaseCapture();
                Native.PostMessage(owner.Handle, Native.WM_SYSCOMMAND, (IntPtr)(Native.SC_SIZE + edge), m.LParam);
                return;
            }
            base.WndProc(ref m);
        }

        public void Dispose() { DestroyHandle(); }
    }

    /// <summary>Ventana con la cara de Kinora: sin marco de Windows, esquinas redondas y sombra propia.</summary>
    internal class BrandForm : Form
    {
        public const int Radius = 12;
        private Halo halo;
        private Size clipped;

        public float UiScale = 1f;
        public virtual bool Resizable { get { return false; } }
        public bool Rounded { get { return IsHandleCreated && !Native.IsZoomed(Handle) && !Native.IsIconic(Handle) && !FillsScreen; } }
        protected bool FillsScreen;

        public BrandForm()
        {
            FormBorderStyle = FormBorderStyle.None;
            AutoScaleMode = AutoScaleMode.None;
            StartPosition = FormStartPosition.Manual;
            BackColor = Brand.Night;
            ForeColor = Brand.Text;
            Text = "Kinora";
            Icon = Brand.AppIcon;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer
                | ControlStyles.UserPaint | ControlStyles.ResizeRedraw, true);
        }

        public int Px(float value) { return (int)Math.Round(value * UiScale); }

        protected override void OnHandleCreated(EventArgs e)
        {
            UiScale = Native.Scale(Handle);
            Native.KeepSquare(Handle);
            base.OnHandleCreated(e);
            if (halo != null) halo.Dispose();
            halo = new Halo(this);
            clipped = Size.Empty;
            Reshape();
        }

        protected override void OnHandleDestroyed(EventArgs e)
        {
            if (halo != null) { halo.Dispose(); halo = null; }
            base.OnHandleDestroyed(e);
        }

        /// <summary>Recorta las esquinas; a pantalla completa o maximizada no hay recorte.</summary>
        protected void Reshape()
        {
            if (!IsHandleCreated) return;
            var want = Rounded ? Size : new Size(-1, -1);
            if (want != clipped && !Native.IsIconic(Handle))
            {
                clipped = want;
                int d = Px(Radius * 2 - 2);
                Native.SetWindowRgn(Handle, Rounded ? Native.CreateRoundRectRgn(1, 1, Width, Height, d, d) : IntPtr.Zero, true);
            }
            if (halo != null) halo.Follow();
        }

        /// <summary>Devuelve la sombra a su sitio cuando otra ventana de la app pasó al frente.</summary>
        public void KeepHalo() { if (halo != null) halo.Follow(); }

        protected override void OnVisibleChanged(EventArgs e) { base.OnVisibleChanged(e); Reshape(); }

        protected override void OnPaint(PaintEventArgs e)
        {
            Brand.Backdrop(e.Graphics, ClientRectangle);
            Brand.Smooth(e.Graphics);
        }

        protected override void WndProc(ref Message m)
        {
            switch (m.Msg)
            {
                // Windows no pinta nada de su marco, ni siquiera al ganar o perder el foco.
                case Native.WM_NCPAINT:
                case Native.WM_NCUAHDRAWCAPTION:
                case Native.WM_NCUAHDRAWFRAME:
                    return;
                case Native.WM_NCACTIVATE:
                    m.Result = (IntPtr)1;
                    return;
            }
            base.WndProc(ref m);
            if (m.Msg == Native.WM_WINDOWPOSCHANGED) Reshape();
        }
    }
}
