using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;

namespace Kinora
{
    /// <summary>Botón en forma de píldora: azul el principal, vidrio los demás.</summary>
    internal sealed class Pill : Button
    {
        private readonly bool primary;
        private readonly float scale;
        private bool hover, down;

        public Pill(string text, bool primary, float scale)
        {
            this.primary = primary;
            this.scale = scale;
            Font = Brand.Font(13.5f, scale, true);
            Cursor = Cursors.Hand;
            Fit(text);
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer
                | ControlStyles.SupportsTransparentBackColor, true);
            BackColor = Color.Transparent;
        }

        /// <summary>Pone el texto y ajusta el ancho a él.</summary>
        public void Fit(string text)
        {
            Text = text;
            Size = new Size(TextRenderer.MeasureText(text, Font).Width + (int)(34 * scale), (int)(38 * scale));
        }

        protected override void OnMouseEnter(EventArgs e) { hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { hover = down = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnMouseDown(MouseEventArgs e) { down = true; Invalidate(); base.OnMouseDown(e); }
        protected override void OnMouseUp(MouseEventArgs e) { down = false; Invalidate(); base.OnMouseUp(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            InvokePaintBackground(this, e);
            var g = e.Graphics;
            Brand.Smooth(g);
            var r = new RectangleF(2, 2, Width - 4, Height - 4);
            using (var path = Brand.Round(r, r.Height / 2))
            {
                if (primary)
                {
                    Color top = hover ? Color.FromArgb(120, 176, 255) : Brand.Bright, end = down ? Color.FromArgb(24, 74, 214) : Brand.Accent;
                    using (var brush = new LinearGradientBrush(r, top, end, 90f)) g.FillPath(brush, path);
                }
                else
                {
                    using (var brush = new SolidBrush(Color.FromArgb(down ? 26 : hover ? 56 : 34, 140, 176, 255))) g.FillPath(brush, path);
                }
                using (var pen = new Pen(Color.FromArgb(primary ? 120 : 70, 170, 204, 255), scale)) g.DrawPath(pen, path);
                if (Focused && ShowFocusCues)
                    using (var pen = new Pen(Color.White, 1.6f * scale)) g.DrawPath(pen, path);
            }
            TextRenderer.DrawText(g, Text, Font, ClientRectangle, Brand.Text,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
        }
    }

    /// <summary>Aviso de Kinora. Sustituye a los cuadros de mensaje de Windows y a los de la página.</summary>
    internal sealed class Dialog : BrandForm
    {
        private readonly string title, detail, code;
        private Rectangle titleArea, detailArea, codeArea;
        private readonly TextBox input;
        private readonly Font titleFont, detailFont, codeFont;

        private Dialog(IWin32Window owner, string title, string detail, string code, string field, string[] buttons)
        {
            this.title = title;
            this.detail = detail ?? "";
            this.code = code;
            ShowInTaskbar = owner == null;
            KeyPreview = true;
            CreateHandle();
            var parent = owner as BrandForm;
            if (parent != null) UiScale = parent.UiScale;
            titleFont = Brand.Font(19, UiScale, true);
            detailFont = Brand.Font(14, UiScale, false);
            codeFont = Brand.Font(28, UiScale, true);

            int width = Px(440), pad = Px(28), y = pad + Px(52) + Px(16), inner = width - 2 * pad;
            const TextFormatFlags wrap = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix | TextFormatFlags.HorizontalCenter
                | TextFormatFlags.TextBoxControl;
            titleArea = new Rectangle(pad, y, inner, TextRenderer.MeasureText(title, titleFont, new Size(inner, 0), wrap).Height);
            y = titleArea.Bottom + Px(8);
            if (this.detail.Length > 0)
            {
                int height = Math.Min(Px(320), TextRenderer.MeasureText(this.detail, detailFont, new Size(inner, 0), wrap).Height);
                detailArea = new Rectangle(pad, y, inner, height);
                y = detailArea.Bottom + Px(8);
            }
            if (code != null)
            {
                codeArea = new Rectangle(pad, y + Px(8), inner, Px(58));
                y = codeArea.Bottom + Px(8);
            }
            if (field != null)
            {
                input = new TextBox
                {
                    Text = field, BorderStyle = BorderStyle.None, BackColor = Color.FromArgb(16, 34, 98), ForeColor = Brand.Text,
                    Font = detailFont, Bounds = new Rectangle(pad + Px(14), y + Px(18), inner - Px(28), Px(22)),
                };
                Controls.Add(input);
                y += Px(52);
            }
            y += Px(16);
            var row = new List<Pill>();
            int total = 0;
            for (int i = 0; i < buttons.Length; i++)
            {
                int answer = i;
                var pill = new Pill(buttons[i], i == 0, UiScale) { TabIndex = i + 1 };
                pill.Click += delegate { Answer = answer; DialogResult = DialogResult.OK; };
                row.Add(pill);
                total += pill.Width + Px(10);
            }
            total -= Px(10);
            bool stacked = total > inner;
            int x = (width - total) / 2;
            foreach (var pill in row)
            {
                pill.Location = stacked ? new Point((width - pill.Width) / 2, y) : new Point(x, y);
                x += pill.Width + Px(10);
                if (stacked) y += pill.Height + Px(8);
                Controls.Add(pill);
            }
            if (!stacked) y += row[0].Height;
            Size = new Size(width, y + pad);
            var area = parent != null ? parent.Bounds : Screen.PrimaryScreen.WorkingArea;
            Location = new Point(area.X + (area.Width - Width) / 2, area.Y + (area.Height - Height) / 2);
            AcceptButton = row[0];
            ActiveControl = input != null ? (Control)input : row[0];
        }

        public int Answer = -1;

        /// <returns>El número del botón elegido; -1 si se cerró con Escape.</returns>
        public static int Show(IWin32Window owner, string title, string detail, params string[] buttons)
        {
            using (var dialog = new Dialog(owner, title, detail, null, null, buttons)) { dialog.ShowDialog(owner); return dialog.Answer; }
        }

        public static bool ShowCode(IWin32Window owner, string title, string detail, string code, params string[] buttons)
        {
            using (var dialog = new Dialog(owner, title, detail, code, null, buttons)) { dialog.ShowDialog(owner); return dialog.Answer == 0; }
        }

        public static string Ask(IWin32Window owner, string title, string value, params string[] buttons)
        {
            using (var dialog = new Dialog(owner, title, null, null, value ?? "", buttons))
            {
                dialog.ShowDialog(owner);
                return dialog.Answer == 0 ? dialog.input.Text : null;
            }
        }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Escape) DialogResult = DialogResult.Cancel;
            base.OnKeyDown(e);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            var g = e.Graphics;
            int logo = Px(52);
            g.DrawImage(Brand.Logo, (Width - logo) / 2, Px(28), logo, logo);
            const TextFormatFlags wrap = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix | TextFormatFlags.HorizontalCenter
                | TextFormatFlags.TextBoxControl | TextFormatFlags.EndEllipsis;
            TextRenderer.DrawText(g, title, titleFont, titleArea, Brand.Text, wrap);
            if (detail.Length > 0) TextRenderer.DrawText(g, detail, detailFont, detailArea, Brand.Muted, wrap);
            if (code != null)
            {
                int gap = Px(8), cell = Px(46), start = (Width - (cell * code.Length + gap * (code.Length - 1))) / 2;
                for (int i = 0; i < code.Length; i++)
                {
                    var r = new Rectangle(start + i * (cell + gap), codeArea.Y, cell, codeArea.Height);
                    Glass(g, r, 12);
                    TextRenderer.DrawText(g, code[i].ToString(), codeFont, r, Brand.Text,
                        TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding);
                }
            }
            if (input != null)
            {
                var r = Rectangle.Inflate(input.Bounds, Px(14), Px(10));
                using (var path = Brand.Round(r, Px(12)))
                using (var brush = new SolidBrush(input.BackColor))
                using (var pen = new Pen(Brand.Edge, UiScale)) { g.FillPath(brush, path); g.DrawPath(pen, path); }
            }
        }

        private void Glass(Graphics g, Rectangle r, float radius)
        {
            using (var path = Brand.Round(r, Px(radius)))
            using (var brush = new SolidBrush(Color.FromArgb(38, 140, 176, 255)))
            using (var pen = new Pen(Color.FromArgb(90, 150, 190, 255), UiScale)) { g.FillPath(brush, path); g.DrawPath(pen, path); }
        }

        protected override void WndProc(ref Message m)
        {
            base.WndProc(ref m);
            // Se mueve agarrándolo de cualquier parte sin botones.
            if (m.Msg == Native.WM_NCHITTEST && (int)m.Result == Native.HTCLIENT) m.Result = (IntPtr)Native.HTCAPTION;
        }
    }

    internal sealed class MenuEntry
    {
        public string Text, Keys;
        public Action Run;
        public bool Enabled = true;
        public bool IsLine { get { return Text == null; } }
    }

    /// <summary>Menú desplegable de Kinora (el de la barra y el de clic derecho en los textos).</summary>
    internal sealed class DropMenu : BrandForm
    {
        private readonly List<MenuEntry> entries;
        private readonly List<Rectangle> rows = new List<Rectangle>();
        private readonly Font font, small;
        private int hot = -1;
        private bool closing;

        public DropMenu(BrandForm owner, List<MenuEntry> entries, Point at, bool alignRight)
        {
            this.entries = entries;
            ShowInTaskbar = false;
            KeyPreview = true;
            CreateHandle();
            UiScale = owner.UiScale;
            font = Brand.Font(13.5f, UiScale, false);
            small = Brand.Font(12, UiScale, false);
            int width = Px(170), y = Px(8);
            foreach (var entry in entries)
                if (!entry.IsLine)
                    width = Math.Max(width, TextRenderer.MeasureText(entry.Text, font).Width + Px(44)
                        + (entry.Keys == null ? 0 : TextRenderer.MeasureText(entry.Keys, small).Width + Px(24)));
            foreach (var entry in entries)
            {
                int height = Px(entry.IsLine ? 11 : 34);
                rows.Add(new Rectangle(Px(7), y, width - Px(14), height));
                y += height;
            }
            Size = new Size(width, y + Px(8));
            var screen = Screen.FromPoint(at).WorkingArea;
            int x = alignRight ? at.X - Width : at.X;
            Location = new Point(Math.Max(screen.X, Math.Min(x, screen.Right - Width)), Math.Max(screen.Y, Math.Min(at.Y, screen.Bottom - Height)));
        }

        private void Dismiss() { if (!closing) { closing = true; Close(); } }

        protected override void OnDeactivate(EventArgs e) { base.OnDeactivate(e); Dismiss(); }

        private void Pick(int index)
        {
            if (index < 0 || entries[index].IsLine || !entries[index].Enabled) return;
            var run = entries[index].Run;
            var owner = Owner;
            Dismiss();
            if (owner != null) owner.BeginInvoke(run); else run();
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            int next = rows.FindIndex(r => r.Contains(e.Location));
            if (next >= 0 && (entries[next].IsLine || !entries[next].Enabled)) next = -1;
            if (next != hot) { hot = next; Invalidate(); }
        }

        protected override void OnMouseUp(MouseEventArgs e) { Pick(rows.FindIndex(r => r.Contains(e.Location))); }

        protected override bool ProcessCmdKey(ref Message msg, Keys key)
        {
            if (key == Keys.Escape) { Dismiss(); return true; }
            if (key == Keys.Enter) { Pick(hot); return true; }
            if (key == Keys.Down || key == Keys.Up)
            {
                int step = key == Keys.Down ? 1 : -1, next = hot;
                for (int i = 0; i < entries.Count; i++)
                {
                    next = next < 0 && step < 0 ? entries.Count - 1 : (next + step + entries.Count) % entries.Count;
                    if (!entries[next].IsLine && entries[next].Enabled) break;
                }
                hot = next;
                Invalidate();
                return true;
            }
            return base.ProcessCmdKey(ref msg, key);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            var g = e.Graphics;
            for (int i = 0; i < entries.Count; i++)
            {
                var r = rows[i];
                if (entries[i].IsLine)
                {
                    using (var pen = new Pen(Color.FromArgb(60, 150, 190, 255), UiScale)) g.DrawLine(pen, r.X + Px(8), r.Y + r.Height / 2, r.Right - Px(8), r.Y + r.Height / 2);
                    continue;
                }
                if (i == hot)
                    using (var path = Brand.Round(r, Px(8)))
                    using (var brush = new SolidBrush(Color.FromArgb(150, Brand.Accent))) g.FillPath(brush, path);
                var inner = Rectangle.Inflate(r, -Px(12), 0);
                var color = entries[i].Enabled ? Brand.Text : Color.FromArgb(105, 122, 176);
                TextRenderer.DrawText(g, entries[i].Text, font, inner, color, TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding);
                if (entries[i].Keys != null)
                    TextRenderer.DrawText(g, entries[i].Keys, small, inner, Brand.Muted, TextFormatFlags.VerticalCenter | TextFormatFlags.Right | TextFormatFlags.NoPadding);
            }
        }
    }

    /// <summary>Tarjeta de una descarga, abajo a la derecha de la ventana.</summary>
    internal sealed class Toast : BrandForm
    {
        private readonly BrandForm parent;
        private readonly Font titleFont, font;
        private readonly Pill action;
        private string name, status = "Empezando…";
        private float progress;
        private Action onAction;
        private Rectangle closeArea;

        public Toast(BrandForm parent, string name)
        {
            this.parent = parent;
            this.name = name;
            ShowInTaskbar = false;
            CreateHandle();
            UiScale = parent.UiScale;
            titleFont = Brand.Font(13.5f, UiScale, true);
            font = Brand.Font(12.5f, UiScale, false);
            Size = new Size(Px(340), Px(128));
            closeArea = new Rectangle(Width - Px(38), Px(10), Px(28), Px(28));
            action = new Pill("Abrir carpeta", false, UiScale) { TabStop = false };
            action.Location = new Point(Width - action.Width - Px(16), Height - action.Height - Px(12));
            action.Click += delegate { if (onAction != null) onAction(); };
            Controls.Add(action);
            Place();
        }

        protected override bool ShowWithoutActivation { get { return true; } }

        public void Place()
        {
            var b = parent.Bounds;
            Location = new Point(b.Right - Width - Px(20), b.Bottom - Height - Px(20));
        }

        public void Update(string status, float progress, string button, Action run)
        {
            this.status = status;
            this.progress = progress;
            onAction = run;
            if (action.Text != button) action.Text = button;
            action.Visible = button != null;
            Invalidate();
        }

        /// <summary>Un aviso con texto en vez de barra de progreso.</summary>
        public void Announce(string text, string button, Action run)
        {
            action.Fit(button);
            action.Location = new Point(Width - action.Width - Px(16), Height - action.Height - Px(12));
            Update(text, -1, button, run);
        }

        protected override void OnMouseMove(MouseEventArgs e) { Cursor = closeArea.Contains(e.Location) ? Cursors.Hand : Cursors.Default; }
        protected override void OnMouseUp(MouseEventArgs e) { if (closeArea.Contains(e.Location)) Close(); }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            var g = e.Graphics;
            int logo = Px(34);
            g.DrawImage(Brand.Logo, Px(16), Px(16), logo, logo);
            const TextFormatFlags line = TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding;
            TextRenderer.DrawText(g, name, titleFont, new Rectangle(Px(62), Px(15), Width - Px(106), Px(20)), Brand.Text, line);
            if (progress < 0)
                TextRenderer.DrawText(g, status, font, new Rectangle(Px(62), Px(37), Width - Px(80), Px(38)), Brand.Muted, line | TextFormatFlags.WordBreak);
            else PaintProgress(g, line);
            using (var pen = new Pen(Brand.Muted, 1.4f * UiScale))
            {
                float x = closeArea.X + closeArea.Width / 2f, y = closeArea.Y + closeArea.Height / 2f, d = Px(4.5f);
                g.DrawLine(pen, x - d, y - d, x + d, y + d);
                g.DrawLine(pen, x - d, y + d, x + d, y - d);
            }
        }

        private void PaintProgress(Graphics g, TextFormatFlags line)
        {
            TextRenderer.DrawText(g, status, font, new Rectangle(Px(62), Px(35), Width - Px(80), Px(18)), Brand.Muted, line);
            var bar = new RectangleF(Px(16), Px(63), Width - Px(32), Px(6));
            using (var path = Brand.Round(bar, bar.Height / 2))
            using (var brush = new SolidBrush(Color.FromArgb(50, 150, 190, 255))) g.FillPath(brush, path);
            if (progress > 0)
            {
                bar.Width = Math.Max(bar.Height, bar.Width * Math.Min(1f, progress));
                using (var path = Brand.Round(bar, bar.Height / 2))
                using (var brush = new SolidBrush(Brand.Bright)) g.FillPath(brush, path);
            }
        }
    }
}
