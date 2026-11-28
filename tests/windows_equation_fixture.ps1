Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$form=New-Object Windows.Forms.Form
$form.Text="Helpie equation fixture $PID"
$form.ClientSize=New-Object Drawing.Size(800,450)
$form.BackColor=[Drawing.Color]::White
$label=New-Object Windows.Forms.Label
$label.Text='2x + 3 = 11'
$label.Font=New-Object Drawing.Font('Arial',36)
$label.Location=New-Object Drawing.Point(100,120)
$label.AutoSize=$true
$form.Controls.Add($label)
$form.ShowInTaskbar=$false
[Windows.Forms.Application]::Run($form)
