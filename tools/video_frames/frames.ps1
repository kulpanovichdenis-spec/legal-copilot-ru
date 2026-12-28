# Кадры из видео средствами Windows (Windows.Media.Editing), без ffmpeg. Вызывает storyboard.py.
param([string]$Src,[string]$Out,[double]$Step=0.5,[double]$From=0,[double]$To=0)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
[void][Windows.Media.Editing.MediaClip,Windows.Media.Editing,ContentType=WindowsRuntime]
[void][Windows.Media.Editing.MediaComposition,Windows.Media.Editing,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.ImageStream,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods()|?{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function Wait-Op($op,$t){$k=$asTask.MakeGenericMethod($t).Invoke($null,@($op));[void]$k.Wait(60000);$k.Result}
New-Item -ItemType Directory -Force $Out|Out-Null
$f=Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Src)) ([Windows.Storage.StorageFile])
$clip=Wait-Op ([Windows.Media.Editing.MediaClip]::CreateFromFileAsync($f)) ([Windows.Media.Editing.MediaClip])
$vp=$clip.GetVideoEncodingProperties()
$comp=New-Object Windows.Media.Editing.MediaComposition
$ct=[Windows.Media.Editing.MediaClip]; $ic=[System.Collections.Generic.ICollection`1].MakeGenericType($ct); [void]$ic.GetMethod("Add").Invoke($comp.Clips,@($clip))
$dur=$comp.Duration.TotalSeconds
"$([IO.Path]::GetFileName($Src)): $dur s, $($vp.Width)x$($vp.Height)"
$n=0
$end=if($To -gt 0 -and $To -lt $dur){$To}else{$dur}
for($i=0;($t=[Math]::Round($From+$i*$Step,2)) -lt $end-0.05;$i++){
 $s=Wait-Op ($comp.GetThumbnailAsync([TimeSpan]::FromSeconds($t),1280,0,[Windows.Media.Editing.VideoFramePrecision]::NearestFrame)) ([Windows.Graphics.Imaging.ImageStream])
 $net=[System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($s)
 $fs=[IO.File]::Create((Join-Path $Out ('{0:000.00}.jpg' -f $t).Replace(',','.')))
 $net.CopyTo($fs);$fs.Close();$net.Dispose();$n++
}
"frames: $n"
