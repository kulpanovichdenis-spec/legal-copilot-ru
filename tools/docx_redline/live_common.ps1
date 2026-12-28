# Общие функции для работы с уже запущенным Word юриста (живой документ, без копии).
# Подключается через dot-source из live.ps1 и apply_ops.ps1 -Live.

# GetActiveObject отдаёт Word, запущенный первым, — это может быть скрытый фоновый процесс (/Automation), а не окно юриста.
# Поэтому сначала берём верхнее видимое окно Word и его объектную модель; GetActiveObject — запасной путь.
function Get-VisibleWord {
  if (-not ('LiveWordWindow' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class LiveWordWindow {
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string cls, string title);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("oleacc.dll")] static extern int AccessibleObjectFromWindow(IntPtr h, uint id, ref Guid iid, [MarshalAs(UnmanagedType.IDispatch)] out object obj);
  static IntPtr FindDeep(IntPtr parent, string cls) {
    IntPtr child = IntPtr.Zero;
    while ((child = FindWindowEx(parent, child, null, null)) != IntPtr.Zero) {
      IntPtr hit = FindWindowEx(parent, IntPtr.Zero, cls, null);
      if (hit != IntPtr.Zero) return hit;
      hit = FindDeep(child, cls);
      if (hit != IntPtr.Zero) return hit;
    }
    return IntPtr.Zero;
  }
  public static object Get() {
    IntPtr top = IntPtr.Zero;
    while ((top = FindWindowEx(IntPtr.Zero, top, "OpusApp", null)) != IntPtr.Zero) {
      if (!IsWindowVisible(top)) continue;
      IntPtr pane = FindDeep(top, "_WwG");
      if (pane == IntPtr.Zero) continue;
      Guid iid = new Guid("00020400-0000-0000-C000-000000000046");
      object obj;
      if (AccessibleObjectFromWindow(pane, 0xFFFFFFF0, ref iid, out obj) == 0 && obj != null) return obj;
    }
    return null;
  }
}
'@
  }
  $win = [LiveWordWindow]::Get()
  if ($win) { $win.Application }
}

function Get-RunningWord {
  try { $visible = Get-VisibleWord } catch { $visible = $null }
  if ($visible) { return $visible }
  try { [Runtime.InteropServices.Marshal]::GetActiveObject('Word.Application') }
  catch { throw 'Word не запущен или недоступен (например, открыт с правами администратора). Откройте документ в обычном Word.' }
}

# Документ по -Doc (полный путь, имя файла или часть пути); без -Doc — активный.
function Get-LiveDocument($wordApp, [string]$docArg) {
  if ($wordApp.Documents.Count -eq 0) { throw 'В Word нет открытых документов' }
  if (-not $docArg) {
    try { $active = $wordApp.ActiveDocument } catch { throw 'Нет активного документа (возможно, он открыт в режиме защищённого просмотра — нажмите «Разрешить редактирование»)' }
    Assert-NotAnonymizerOriginal $active.FullName
    return $active
  }
  $hits = @(foreach ($x in $wordApp.Documents) {
    if ($x.FullName -eq $docArg -or $x.Name -eq $docArg -or $x.FullName.IndexOf($docArg, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $x }
  })
  if ($hits.Count -eq 0) { throw "Среди открытых в Word нет документа «$docArg»" }
  if ($hits.Count -gt 1) { throw "Под «$docArg» подходит несколько открытых документов: $(($hits | ForEach-Object { $_.FullName }) -join '; ')" }
  Assert-NotAnonymizerOriginal $hits[0].FullName
  $hits[0]
}

# Оригиналы из workflow\_anonymizer агенту не читаются (CLAUDE.md, «Конфиденциальность»); исключение — черновики проекта.
function Assert-NotAnonymizerOriginal([string]$fullName) {
  if ($fullName -match '(?i)\\workflow\\_anonymizer\\' -and $fullName -notmatch '\\черновики\\') {
    throw "Документ лежит в workflow\_anonymizer: оригиналы оттуда агенту не читаются. Работайте с обезличенной копией (.anon.md) или черновиком проекта."
  }
}

# Номер абзаца (как в apply_ops -List) для позиции в документе.
function Get-ParagraphIndex($doc, [int]$pos) {
  if ($pos -le 0) { return 1 }
  $n = $doc.Range(0, $pos).Paragraphs.Count
  if ($doc.Range($pos - 1, $pos).Text -eq [string][char]13) { $n++ }
  $n
}

# PDF, открытые у юриста: окна просмотрщиков (Acrobat, Foxit, Sumatra, PDF-XChange, браузеры) и файлы из их командной строки.
# Путь по заголовку окна ищется: командная строка просмотрщика -> «Недавние» Windows (.lnk) -> типичные папки.
$pdfViewers = 'Acrobat', 'AcroRd32', 'FoxitPDFReader', 'FoxitPDFEditor', 'FoxitPhantomPDF', 'SumatraPDF', 'PDFXEdit', 'msedge', 'chrome', 'firefox', 'browser'

function Get-PdfPathsFromCommandLines {
  $found = @{}
  foreach ($name in $pdfViewers) {
    $procs = @(Get-CimInstance Win32_Process -Filter "Name='$name.exe'" -ErrorAction SilentlyContinue)
    foreach ($pr in $procs) {
      if (-not $pr.CommandLine) { continue }
      foreach ($m in [regex]::Matches($pr.CommandLine, '"([^"]+\.pdf)"|(\S+\.pdf)(?=\s|$)', 'IgnoreCase')) {
        $cand = if ($m.Groups[1].Success) { $m.Groups[1].Value } else { $m.Groups[2].Value }
        if ($cand -match '^file:///') { $cand = [Uri]::UnescapeDataString($cand.Substring(8)).Replace('/', '\') }
        if (Test-Path -LiteralPath $cand) { $found[(Get-Item -LiteralPath $cand).FullName] = $name }
      }
    }
  }
  $found
}

function Find-PdfByName([string]$fileName, $cmdPaths) {
  foreach ($k in $cmdPaths.Keys) { if ([IO.Path]::GetFileName($k) -eq $fileName) { return @($k, 'командная строка просмотрщика') } }
  $lnk = Join-Path $env:APPDATA ("Microsoft\Windows\Recent\" + $fileName + '.lnk')
  if (Test-Path -LiteralPath $lnk) {
    $target = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk).TargetPath
    if ($target -and (Test-Path -LiteralPath $target)) { return @($target, 'недавние файлы Windows') }
  }
  $roots = @("$env:USERPROFILE\Downloads", "$env:USERPROFILE\Desktop", "$env:USERPROFILE\Documents", "$env:APPDATA\1C", $env:TEMP)
  foreach ($r in $roots) {
    if (-not (Test-Path -LiteralPath $r)) { continue }
    $hit = Get-ChildItem -LiteralPath $r -Recurse -File -Filter $fileName -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($hit) { return @($hit.FullName, "поиск в $r") }
  }
  @($null, 'путь не найден')
}

# Список открытых PDF: Name, Path, Source, Viewer.
function Get-OpenPdfs {
  $cmdPaths = Get-PdfPathsFromCommandLines
  $items = New-Object System.Collections.Generic.List[object]
  $seen = @{}
  foreach ($name in $pdfViewers) {
    foreach ($pr in @(Get-Process -Name $name -ErrorAction SilentlyContinue)) {
      $title = $pr.MainWindowTitle
      if (-not $title -or $title -notmatch '(?i)\.pdf') { continue }
      $m = [regex]::Match($title, '(?i)^(.*?\.pdf)')
      if (-not $m.Success) { continue }
      $fileName = $m.Groups[1].Value.Trim()
      $res = Find-PdfByName $fileName $cmdPaths
      $key = if ($res[0]) { $res[0] } else { "$name|$fileName" }
      if ($seen.ContainsKey($key)) { continue }
      $seen[$key] = $true
      $items.Add([pscustomobject]@{ Name = $fileName; Path = $res[0]; Source = $res[1]; Viewer = $name })
    }
  }
  # Файлы из командной строки, у которых окно сейчас не на переднем плане (другие вкладки Acrobat и т. п.).
  foreach ($k in $cmdPaths.Keys) {
    if ($seen.ContainsKey($k)) { continue }
    $seen[$k] = $true
    $items.Add([pscustomobject]@{ Name = [IO.Path]::GetFileName($k); Path = $k; Source = 'командная строка просмотрщика (окно не активно)'; Viewer = $cmdPaths[$k] })
  }
  $items
}
