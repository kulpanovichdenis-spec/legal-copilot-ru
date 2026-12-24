# Что открыто в Word у юриста и что выделено — для работы с документом прямо из чата.
# Запуск: powershell -NoProfile -ExecutionPolicy Bypass -File tools/docx_redline/live.ps1 [-Selection] [-Doc "<имя или путь>"]
#   без ключей — список открытых документов и сводка по активному;
#   -Selection — текст выделения (или абзаца под курсором) с номерами абзацев для поля p в ops.json.
# Текст всего документа с номерами абзацев: apply_ops.ps1 -Live -List. Правки в открытый документ: apply_ops.ps1 -Live -OpsPath.
#   -Pdf — открытые PDF (окна Acrobat, Foxit, Sumatra, PDF-XChange, браузеров) с полным путём к файлу;
#   -PdfText "<имя или путь>" [-Out <файл.txt>] — текст PDF по страницам (без -Out — в вывод);
#     страницы-сканы распознаются локальным Tesseract, -NoOcr — не распознавать.
# Word не запускается и документы не открываются/закрываются: только чтение уже открытого.
param(
  [string]$Doc,
  [switch]$Selection,
  [switch]$Pdf,
  [string]$PdfText,
  [switch]$NoOcr,
  [string]$Out
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false) } catch {}
. (Join-Path $PSScriptRoot 'live_common.ps1')

$word = $null
try {
  if ($Pdf -or $PdfText) {
    $pdfs = @(Get-OpenPdfs)
    if ($Pdf) {
      Write-Output ("Открыто PDF: {0}" -f $pdfs.Count)
      $k = 0
      foreach ($it in $pdfs) {
        $k++
        $where = if ($it.Path) { $it.Path } else { 'путь не найден — спросить юриста' }
        Write-Output ("[{0}] {1} ({2}) — {3} [{4}]" -f $k, $it.Name, $it.Viewer, $where, $it.Source)
      }
      if (-not $PdfText) { return }
    }
    if (Test-Path -LiteralPath $PdfText -PathType Leaf) {
      $target = (Get-Item -LiteralPath $PdfText).FullName
    } else {
      $hits = @($pdfs | Where-Object { $_.Path -and ($_.Name -eq $PdfText -or $_.Path.IndexOf($PdfText, [StringComparison]::OrdinalIgnoreCase) -ge 0) })
      if ($hits.Count -eq 0) { throw "Среди открытых PDF нет «$PdfText» (или путь к нему не найден): список — live.ps1 -Pdf" }
      if ($hits.Count -gt 1) { throw "Под «$PdfText» подходит несколько PDF: $(($hits | ForEach-Object { $_.Path }) -join '; ')" }
      $target = $hits[0].Path
    }
    Assert-NotAnonymizerOriginal $target
    Write-Output ("PDF: {0}" -f $target)
    $py = @((Join-Path $PSScriptRoot 'pdf_text.py'), $target)
    if ($Out) { $py += @('--out', $Out) }
    if ($NoOcr) { $py += '--no-ocr' }
    & python @py
    if ($LASTEXITCODE -ne 0) { throw 'pdf_text.py завершился с ошибкой' }
    return
  }
  $word = Get-RunningWord
  if (-not $Selection) {
    $count = $word.Documents.Count
    Write-Output ("Открыто в Word: {0}" -f $count)
    if ($count -eq 0) { return }
    $activeName = try { $word.ActiveDocument.FullName } catch { '' }
    $k = 0
    foreach ($x in $word.Documents) {
      $k++
      $mark = if ($x.FullName -eq $activeName) { '*' } else { ' ' }
      $state = if ($x.Path) { if ($x.Saved) { 'сохранён' } else { 'есть несохранённые изменения' } } else { 'новый, ещё не сохранён в файл' }
      if ($x.ReadOnly) { $state += '; ТОЛЬКО ДЛЯ ЧТЕНИЯ' }
      Write-Output ("{0} [{1}] {2} ({3})" -f $mark, $k, $x.FullName, $state)
    }
  }
  $d = Get-LiveDocument $word $Doc
  if ($d.ReadOnly) {
    Write-Output 'ВНИМАНИЕ: документ открыт ТОЛЬКО ДЛЯ ЧТЕНИЯ, правки на месте не сохранятся. До правок сказать юристу: переоткрыть для редактирования.'
  }
  if (-not $Selection) {
    Write-Output ("Документ: {0}" -f $d.FullName)
    Write-Output ("Абзацев: {0}; режим исправлений: {1}; исправлений: {2}; комментариев: {3}" -f $d.Paragraphs.Count, $(if ($d.TrackRevisions) { 'вкл' } else { 'выкл' }), $d.Revisions.Count, $d.Comments.Count)
    return
  }
  # Выделение есть только у окна документа; у неактивного документа берём его первое окно.
  $sel = if ($d.FullName -eq $word.ActiveDocument.FullName) { $word.Selection } else { $d.Windows.Item(1).Selection }
  $s = $sel.Start; $e = $sel.End
  $pFrom = Get-ParagraphIndex $d $s
  $pTo = if ($e -gt $s) { Get-ParagraphIndex $d ($e - 1) } else { $pFrom }
  Write-Output ("Документ: {0}" -f $d.FullName)
  if ($e -le $s) {
    Write-Output ("Курсор в абзаце {0} (ничего не выделено):" -f $pFrom)
    Write-Output ($d.Paragraphs.Item($pFrom).Range.Text.TrimEnd([char]13, [char]7))
  } else {
    Write-Output ("Выделено: абзацы {0}–{1}, знаков {2}" -f $pFrom, $pTo, ($e - $s))
    Write-Output '--- выделенный текст ---'
    Write-Output ($d.Range($s, $e).Text -replace "`r", "`n" -replace [string][char]7, '')
    Write-Output '--- абзацы целиком (номер<TAB>текст) ---'
    for ($n = $pFrom; $n -le $pTo; $n++) {
      Write-Output ("{0}`t{1}" -f $n, $d.Paragraphs.Item($n).Range.Text.TrimEnd([char]13, [char]7))
    }
  }
}
catch {
  Write-Output ("ERROR: " + $_.Exception.Message)
  $failed = $true
}
finally {
  if ($word) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($word) }
}
if ($failed) { exit 1 }
