<#
Disposable, non-activating equation window. All pixels are drawn locally.
Scale and zoom are fixture drawing scales, not changes to Windows display DPI.
Use -Offscreen for window-only capture without covering the desktop.
StateFile may contain three space-separated values: scroll, zoom, hide (0/1).
#>
param(
    [ValidateSet(100, 125, 150)][int]$Scale = 100,
    [double]$Zoom = 1,
    [int]$Scroll = 0,
    [switch]$HideSecond,
    [switch]$Offscreen,
    [string]$StateFile = "",
    [ValidateRange(1, 600)][int]$DurationSeconds = 60
)

$ErrorActionPreference = "Stop"
if ($Zoom -lt 0.5 -or $Zoom -gt 2) { throw "Zoom must be between 0.5 and 2." }
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$references = if ($PSVersionTable.PSVersion.Major -ge 7) {
    [AppContext]::GetData("TRUSTED_PLATFORM_ASSEMBLIES") -split [IO.Path]::PathSeparator
} else { @("System.Windows.Forms", "System.Drawing") }
Add-Type -ReferencedAssemblies $references -TypeDefinition @'
using System;
using System.Drawing;
using System.Windows.Forms;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
public class HelpieEquationFixture : Form {
    [DllImport("user32.dll")]
    static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    public static void SetDpiAware() {
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch (EntryPointNotFoundException) {}
    }
    readonly float scale;
    readonly string stateFile;
    readonly DateTime until;
    double zoom;
    int scroll;
    bool hide;
    readonly Timer timer = new Timer();
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams {
        get { var p = base.CreateParams; p.ExStyle |= 0x08000000; return p; }
    }
    public HelpieEquationFixture(int percent, double z, int s, bool h, bool off,
                                 string file, int seconds) {
        scale = percent / 100f; zoom = z; scroll = s; hide = h; stateFile = file;
        until = DateTime.UtcNow.AddSeconds(seconds);
        AutoScaleMode = AutoScaleMode.None;
        Text = "Helpie equation fixture " + System.Diagnostics.Process.GetCurrentProcess().Id;
        ShowInTaskbar = false; FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        Location = off ? new Point(-30000, -30000) : new Point(24, 24);
        ClientSize = new Size((int)(800*scale), (int)(450*scale));
        BackColor = Color.White; DoubleBuffered = true;
        timer.Interval = 100;
        timer.Tick += delegate {
            if (DateTime.UtcNow >= until) { timer.Stop(); Close(); return; }
            if (!String.IsNullOrEmpty(stateFile) && File.Exists(stateFile)) {
                try {
                    var parts = File.ReadAllText(stateFile).Trim().Split(' ');
                    int ns; double nz;
                    if (parts.Length == 3 && Int32.TryParse(parts[0], out ns) &&
                        Double.TryParse(parts[1], NumberStyles.Float, CultureInfo.InvariantCulture, out nz) &&
                        nz >= .5 && nz <= 2 && (parts[2] == "0" || parts[2] == "1")) {
                        bool nh = parts[2] == "1";
                        if (ns != scroll || nz != zoom || nh != hide) {
                            scroll = ns; zoom = nz; hide = nh; Invalidate();
                        }
                    }
                } catch (IOException) {}
            }
        };
        Shown += delegate { timer.Start(); };
    }
    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e);
        e.Graphics.ScaleTransform(scale, scale);
        e.Graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
        using (var font = new Font("Arial", (float)(36 * zoom), FontStyle.Regular, GraphicsUnit.Pixel)) {
            e.Graphics.DrawString("y = 2x + 1", font, Brushes.Black, 35, 130-scroll);
            if (!hide) e.Graphics.DrawString("y = -3x + 4", font, Brushes.Black, 405, 130-scroll);
        }
        using (var blue = new SolidBrush(Color.FromArgb(24, 96, 220)))
        using (var orange = new SolidBrush(Color.FromArgb(232, 112, 24)))
        using (var pen = new Pen(Color.Black, 3)) {
            e.Graphics.FillRectangle(blue, 35, 35, 80, 45);
            e.Graphics.FillRectangle(orange, 405, 35, 80, 45);
            e.Graphics.DrawEllipse(pen, 35, 280, 65, 65);
            e.Graphics.DrawRectangle(pen, 405, 280, 65, 65);
        }
        using (var font = new Font("Arial", 18, FontStyle.Regular, GraphicsUnit.Pixel)) {
            e.Graphics.DrawString("Synthetic equation A", font, Brushes.Black, 35, 365);
            e.Graphics.DrawString("Synthetic equation B", font, Brushes.Black, 405, 365);
        }
    }
    protected override void Dispose(bool disposing) {
        if (disposing) timer.Dispose();
        base.Dispose(disposing);
    }
}
'@
[HelpieEquationFixture]::SetDpiAware()
$form = New-Object HelpieEquationFixture($Scale, $Zoom, $Scroll, [bool]$HideSecond, [bool]$Offscreen, $StateFile, $DurationSeconds)
[Windows.Forms.Application]::Run($form)
