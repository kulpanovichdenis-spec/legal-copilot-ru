# Точечный редлайн чужой формы по JSON-списку правок: копия исходника -> правки режимом исправлений Word.
# Исходник не меняется, чужие исправления не принимаются, форматирование вставки наследуется от заменяемого текста.
# Запуск: powershell -NoProfile -ExecutionPolicy Bypass -File tools/docx_redline/apply_ops.ps1 `
#   -Src <форма.docx> -Out <форма rev1 (редлайн).docx> -OpsPath <ops.json> [-Author "<имя>"] [-Initials "<инициалы>"] [-LogPath <лог>]
# Нумерация абзацев для поля p: тот же скрипт с -List (только чтение исходника).
# Живой документ, открытый у юриста в Word: -Live [-Doc "<имя или путь>"] вместо -Src/-Out — правки прямо в открытый
#   документ, одной записью отмены (Ctrl+Z снимает все), без сохранения файла (сохранить сразу — ключ -Save).
# Формат ops.json и правила — tools/docx_redline/README.md; где применять — references/docx-generation.md, «Редлайн».
# Ловушка PowerShell: имена переменных без учёта регистра, поэтому внутри ни одна переменная не повторяет имя параметра.
param(
  [string]$Src,
  [string]$Out,
  [string]$OpsPath,
  [string]$LogPath,
  [string]$Author,
  [string]$Initials,
  [switch]$List,
  [switch]$Overwrite,
  [switch]$Live,
  [string]$Doc,
  [switch]$Save
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false) } catch {}

function Get-FullPath([string]$pathArg) {
  $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($pathArg)
}

# Текст абзаца без знака абзаца (\r) и маркера конца ячейки (\a).
# Файл занят другим процессом (обычно открыт в Word у юриста).
function Test-FileLocked([string]$filePath) {
  if (-not (Test-Path -LiteralPath $filePath)) { return $false }
  try { $fs = [IO.File]::Open($filePath, 'Open', 'ReadWrite', 'None'); $fs.Close(); $false } catch { $true }
}

# Следующее свободное имя: «… revN …» -> «… revN+1 …», иначе «… (2).docx».
function Get-NextFreeName([string]$filePath) {
  $dir = [IO.Path]::GetDirectoryName($filePath)
  $name = [IO.Path]::GetFileName($filePath)
  $m = [regex]::Match($name, '(?i)\brev(\d+)')
  for ($k = 1; $k -lt 100; $k++) {
    if ($m.Success) {
      $candName = $name.Substring(0, $m.Index) + 'rev' + ([int]$m.Groups[1].Value + $k) + $name.Substring($m.Index + $m.Length)
    } else {
      $candName = [IO.Path]::GetFileNameWithoutExtension($name) + ' (' + ($k + 1) + ')' + [IO.Path]::GetExtension($name)
    }
    $cand = Join-Path $dir $candName
    if (-not (Test-Path -LiteralPath $cand)) { return $cand }
  }
  throw "Не найдено свободное имя рядом с $filePath"
}

function Get-BodyText([string]$raw) {
  $raw.TrimEnd([char]13, [char]7)
}

# Ручной номер пункта в начале текста: «4.5.», «4.5» или «а)», затем табуляция или пробелы.
$numRx = '^\s*(\d+(\.\d+)*\.?|[а-яa-z]\))(\t|\s+)'

function Find-Occurrence([string]$hay, [string]$needle, [int]$occNo) {
  $idx = -1
  for ($k = 0; $k -lt $occNo; $k++) {
    $idx = $hay.IndexOf($needle, $idx + 1, [StringComparison]::Ordinal)
    if ($idx -lt 0) { return -1 }
  }
  $idx
}

if ($Live) {
  . (Join-Path $PSScriptRoot 'live_common.ps1')
  if ($Src -or $Out) { throw 'С -Live не задаются -Src и -Out: правки идут в открытый документ (выбор — -Doc)' }
} else {
  if (-not $Src) { throw 'Не задан -Src' }
  $srcFull = Get-FullPath $Src
  if (-not (Test-Path -LiteralPath $srcFull)) { throw "Нет файла: $srcFull" }
}

$logLines = New-Object System.Collections.Generic.List[string]
function Write-Log([string]$line) { $logLines.Add($line); Write-Output $line }

$word = $null
$savedName = $null; $savedInitials = $null; $savedLocal = $null
$d = $null
$outFull = $null
$saved = $false
$prevTrack = $null; $prevTrackFmt = $null
$undoOpen = $false; $editsStarted = $false
try {
  if ($Live) {
    # Уже запущенный Word юриста: не скрываем, не закрываем, не выходим.
    $word = Get-RunningWord
  } else {
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
  }
  if ($List) {
    $d = if ($Live) { Get-LiveDocument $word $Doc } else { $word.Documents.Open($srcFull, $false, $true, $false) }
    $n = 0
    foreach ($para in $d.Paragraphs) {
      $n++
      $ls = $para.Range.ListFormat.ListString
      $prefix = if ($ls) { "[$ls] " } else { '' }
      # Чужое удаление знака абзаца: в итоговом виде абзац склеится со следующим.
      $markRange = $d.Range($para.Range.End - 1, $para.Range.End)
      foreach ($rev in $markRange.Revisions) { if ($rev.Type -eq 2) { $prefix = "[¶ удалён] " + $prefix; break } }
      Write-Output ("{0}`t{1}{2}" -f $n, $prefix, (Get-BodyText $para.Range.Text))
    }
    return
  }

  if (-not $OpsPath) { throw 'Не задан -OpsPath' }
  if ($Live) {
    $d = Get-LiveDocument $word $Doc
    $outFull = $d.FullName
    $srcFull = $d.FullName
  } else {
    if (-not $Out) { throw 'Не задан -Out' }
    $outFull = Get-FullPath $Out
    if ($outFull -eq $srcFull) { throw '-Out совпадает с -Src: правки вносятся только в копию' }
    if ((Test-Path -LiteralPath $outFull) -and -not $Overwrite) { throw "Файл уже есть: $outFull (перезапись — ключ -Overwrite)" }
    if ($Overwrite -and (Test-FileLocked $outFull)) {
      $busy = $outFull
      $outFull = Get-NextFreeName $outFull
      Write-Output ("Выходной файл занят (открыт в Word?): {0}. Сохраняю как: {1}" -f $busy, $outFull)
    }
  }
  $logFull = if ($LogPath) {
    Get-FullPath $LogPath
  } elseif ($Live -and -not $d.Path) {
    # Документ ещё не сохранён в файл: лог во временную папку.
    Join-Path ([IO.Path]::GetTempPath()) ('apply_ops-live-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.ops.log')
  } else {
    $workflow = (Get-FullPath (Join-Path $PSScriptRoot '../../workflow')).TrimEnd('\') + '\'
    if ($outFull.StartsWith($workflow, [StringComparison]::OrdinalIgnoreCase)) {
      $parts = $outFull.Substring($workflow.Length).Split('\')
    } else {
      $parts = @()
    }
    if ($parts.Count -ge 2 -and $parts[0] -notmatch '^[_.]') {
      # Группа «1С» (tools/workflow_layout.py, GROUP_DIRS): дело — её подпапка.
      $caseRoot = if ($parts[0] -cin @('1С', '1C') -and $parts.Count -ge 3) { Join-Path (Join-Path $workflow $parts[0]) $parts[1] } else { Join-Path $workflow $parts[0] }
      $run = Join-Path $caseRoot ("_llm/runs/" + [Guid]::NewGuid().ToString("N") + "/logs")
      [void][IO.Directory]::CreateDirectory($run)
      Join-Path $run ([IO.Path]::GetFileNameWithoutExtension($outFull) + '.ops.log')
    } else {
      [IO.Path]::ChangeExtension($outFull, '.ops.log')
    }
  }

  $parsed = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText((Get-FullPath $OpsPath), [Text.Encoding]::UTF8))
  # @() снаружи: if-выражение разворачивает массив из одной операции в скаляр.
  $opList = @(if ($parsed -is [array]) { $parsed } else { $parsed.ops })
  if ($opList.Count -eq 0) { throw 'В ops.json нет операций' }

  if (-not $Live) {
    Copy-Item -LiteralPath $srcFull -Destination $outFull -Force
    $d = $word.Documents.Open($outFull, $false, $false, $false)
  }

  # Снимок абзацев до правок: все позиции считаются по исходнику.
  $paras = New-Object System.Collections.Generic.List[object]
  foreach ($para in $d.Paragraphs) {
    $r = $para.Range
    $paras.Add([pscustomobject]@{ Start = $r.Start; End = $r.End; Raw = $r.Text; Live = $r })
  }
  Write-Log ("source: {0}; paragraphs: {1}; ops: {2}" -f $srcFull, $paras.Count, $opList.Count)

  # Разбор и проверка всех операций до первой правки.
  $plan = New-Object System.Collections.Generic.List[object]
  $opNo = 0
  foreach ($op in $opList) {
    $opNo++
    $kind = [string]$op.op
    $tag = "op#$opNo ($kind, p=$($op.p))"
    $pn = [int]$op.p
    if ($pn -lt 1 -or $pn -gt $paras.Count) { throw "$tag`: нет абзаца с таким номером" }
    $pi = $paras[$pn - 1]
    $body = Get-BodyText $pi.Raw
    if ($op.anchor -and -not $body.TrimStart().StartsWith([string]$op.anchor, [StringComparison]::Ordinal)) {
      throw "$tag`: абзац начинается не с anchor. Начало абзаца: «$($body.TrimStart().Substring(0, [Math]::Min(60, $body.TrimStart().Length)))»"
    }
    $occNo = if ($op.occ) { [int]$op.occ } else { 1 }
    $newText = if ($null -ne $op.new) { [string]$op.new } else { '' }
    $s = 0; $e = 0; $expect = $null; $prio = 0
    $numFont = $null; $textFont = $null; $lines = @()
    switch ($kind) {
      { $_ -in 'replace', 'delete', 'insert_after', 'replace_tail' } {
        if (-not $op.find) { throw "$tag`: не задан find" }
        $idx = Find-Occurrence $body ([string]$op.find) $occNo
        if ($idx -lt 0) { throw "$tag`: «$($op.find)» (вхождение $occNo) в абзаце не найдено" }
        $s = $pi.Start + $idx
        if ($kind -eq 'replace_tail') {
          $e = $pi.Start + $body.Length; $expect = $body.Substring($idx)
        } else {
          $e = $s + ([string]$op.find).Length; $expect = [string]$op.find
        }
      }
      { $_ -in 'replace_para', 'comment_para' } {
        $s = $pi.Start; $e = $pi.Start + $body.Length; $expect = $body
        if ($kind -eq 'comment_para') {
          if (-not $op.c) { throw "$tag`: не задан c (текст комментария)" }
          $prio = 1
        }
      }
      'delete_para' {
        if ($pi.Raw.EndsWith([string][char]7)) { throw "$tag`: абзац в конце ячейки таблицы удалить нельзя — используйте replace_para с new = """"" }
        $s = $pi.Start; $e = $pi.End; $expect = $pi.Raw
      }
      'insert_para_after' {
        # Новый абзац (или несколько — строки new через \n) после абзаца p; формат — по образцу like (по умолчанию p).
        if (-not $newText) { throw "$tag`: у insert_para_after пустой new" }
        $s = $pi.Start + $body.Length; $e = $s; $expect = ''; $prio = 0.5
        $lines = @($newText -split "`r?`n")
        $likeNo = if ($op.like) { [int]$op.like } else { $pn }
        if ($likeNo -lt 1 -or $likeNo -gt $paras.Count) { throw "$tag`: нет образцового абзаца like=$likeNo" }
        $model = $paras[$likeNo - 1]
        $modelBody = Get-BodyText $model.Raw
        $autoNum = $model.Live.ListFormat.ListType -ne 0
        $m = [regex]::Match($modelBody, $numRx)
        foreach ($ln in $lines) {
          if (-not $ln.Trim()) { throw "$tag`: пустая строка в new" }
          if ($autoNum -and [regex]::IsMatch($ln, $numRx)) { throw "$tag`: образцовый абзац нумеруется автоматически — номер в new не нужен: «$ln»" }
        }
        if ($m.Success -and $modelBody.Length -gt $m.Length) {
          $numFont = $d.Range($model.Start + $m.Index + ($m.Value.Length - $m.Value.TrimStart().Length), $model.Start + $m.Index + $m.Length - $m.Groups[3].Length).Font.Duplicate
          $textFont = $d.Range($model.Start + $m.Length, $model.Start + $m.Length + 1).Font.Duplicate
        } elseif ($modelBody.Trim()) {
          $first = $modelBody.Length - $modelBody.TrimStart().Length
          $textFont = $d.Range($model.Start + $first, $model.Start + $first + 1).Font.Duplicate
        }
      }
      default { throw "$tag`: неизвестный тип операции «$kind»" }
    }
    if ($kind -eq 'insert_after') { $prio = 0.5 }
    $actual = if ($e -gt $s) { $d.Range($s, $e).Text } else { '' }
    if ($actual -ne $expect) { throw "$tag`: текст диапазона не совпал. Ожидалось «$expect», в документе «$actual»" }
    if ($kind -eq 'delete' -and $newText) { throw "$tag`: у delete не бывает new" }
    if ($kind -eq 'insert_after' -and -not $newText) { throw "$tag`: у insert_after пустой new" }
    if ($kind -eq 'insert_after' -and $newText -match '[\r\n]') { throw "$tag`: перенос строки в insert_after — новый пункт вставляется операцией insert_para_after" }
    $cAt = [string]$op.cat
    if ($cAt) {
      if (-not $op.c) { throw "$tag`: cat задан без c" }
      # Фраза для комментария ищется в новом тексте, а у удаления и comment_para — в исходном.
      $catHay = if ($newText -and $kind -ne 'comment_para') { $newText } else { $expect }
      if ($catHay.IndexOf($cAt, [StringComparison]::Ordinal) -lt 0) { throw "$tag`: фраза cat «$cAt» не найдена в тексте правки" }
      if ($cAt.Length -gt 255) { throw "$tag`: cat длиннее 255 знаков" }
    }
    $plan.Add([pscustomobject]@{
      No = $opNo; Tag = $tag; Kind = $kind; S = $s; E = $e; New = $newText; CAt = $cAt
      Comment = [string]$op.c; NoBold = [bool]$op.nobold; Prio = $prio; Live = $pi.Live
      Key = if ($kind -eq 'insert_after') { $e } else { $s }
      Lines = $lines; NumFont = $numFont; TextFont = $textFont
    })
  }

  # Правки не должны пересекаться (комментарий к абзацу может лежать поверх правок внутри него).
  $edits = @($plan | Where-Object { $_.Kind -ne 'comment_para' } | Sort-Object Key, E)
  for ($k = 1; $k -lt $edits.Count; $k++) {
    if ($edits[$k].Key -lt $edits[$k - 1].E) { throw "$($edits[$k].Tag) пересекается с $($edits[$k - 1].Tag)" }
    $ins = 'insert_after', 'insert_para_after'
    if ($edits[$k].Key -eq $edits[$k - 1].Key -and $edits[$k].Kind -in $ins -and $edits[$k - 1].Kind -in $ins) {
      throw "$($edits[$k].Tag) и $($edits[$k - 1].Tag) вставляют в одну точку — объединить в одну операцию"
    }
  }

  if ($Author) {
    $savedName = $word.UserName; $savedInitials = $word.UserInitials; $savedLocal = $word.Options.UseLocalUserInfo
    $word.Options.UseLocalUserInfo = $true
    $word.UserName = $Author
    if ($Initials) { $word.UserInitials = $Initials }
  }
  Write-Log ("author: {0}" -f $word.UserName)

  $prevTrack = $d.TrackRevisions; $prevTrackFmt = $d.TrackFormatting
  $d.TrackRevisions = $true
  $d.TrackFormatting = $false
  if ($Live) {
    # Все правки — одна запись в истории отмены Word: юрист снимает их одним Ctrl+Z.
    try { $word.UndoRecord.StartCustomRecord('Правки агента (apply_ops)'); $undoOpen = $true } catch {}
  }
  $editsStarted = $true

  # С конца документа к началу: правка не сдвигает позиции ещё не применённых правок.
  $ordered = $plan | Sort-Object @{ Expression = 'Key'; Descending = $true }, @{ Expression = 'Prio'; Descending = $false }
  foreach ($it in $ordered) {
    $target = $null
    switch ($it.Kind) {
      'comment_para' {
        # Живой диапазон абзаца уже учёл правки внутри него; знак абзаца и конец ячейки в комментарий не берём.
        $target = $it.Live.Duplicate
        # Если после абзаца вставлен новый пункт, живой диапазон растянулся на него — комментарий только на исходный абзац.
        $cr = $target.Text.IndexOf([string][char]13)
        if ($cr -ge 0 -and $cr -lt $target.Text.Length - 1) { $target.End = $target.Start + $cr }
        while ($target.End -gt $target.Start -and $target.Text -match '[\r\a]$') { $target.MoveEnd(1, -1) | Out-Null }
      }
      'delete'      { $d.Range($it.S, $it.E).Delete() | Out-Null; $target = $d.Range($it.S, $it.E) }
      'delete_para' { $d.Range($it.S, $it.E).Delete() | Out-Null; $target = $d.Range($it.S, $it.E) }
      'insert_after' {
        $d.Range($it.E, $it.E).InsertAfter($it.New)
        $target = $d.Range($it.E, $it.E + $it.New.Length)
        # Вставка сразу после «4.4.<Tab>» иначе наследует формат номера: берём формат следующего знака (текста пункта, в т. ч. удалённого).
        $before = $d.Range($it.E - 1, $it.E).Text
        $after = $d.Range($target.End, $target.End + 1).Text
        if ($before -eq "`t" -and $after -and $after -notmatch '[\r\a]') {
          $target.Font = $d.Range($target.End, $target.End + 1).Font.Duplicate
        }
      }
      'insert_para_after' {
        # Знак абзаца перед существующим: новый абзац получает свойства исходного (стиль, список), текст — формат образца.
        $joined = [string][char]13 + ($it.Lines -join [string][char]13)
        $d.Range($it.E, $it.E).InsertAfter($joined)
        $pos = $it.E + 1
        foreach ($ln in $it.Lines) {
          $lineRange = $d.Range($pos, $pos + $ln.Length)
          $m = [regex]::Match($ln, $numRx)
          if ($m.Success -and $it.NumFont -and $it.TextFont) {
            $lead = $m.Value.Length - $m.Value.TrimStart().Length
            $d.Range($pos + $lead, $pos + $m.Length - $m.Groups[3].Length).Font = $it.NumFont
            if ($ln.Length -gt $m.Length) { $d.Range($pos + $m.Length, $pos + $ln.Length).Font = $it.TextFont }
          } elseif ($it.TextFont) {
            $lineRange.Font = $it.TextFont
          }
          $pos += $ln.Length + 1
        }
        $target = $d.Range($it.E + 1, $it.E + $joined.Length)
      }
      default {
        # replace / replace_tail / replace_para: новый текст в конец старого (наследует формат), затем удаление старого.
        if ($it.New) {
          $d.Range($it.E, $it.E).InsertAfter($it.New)
          $target = $d.Range($it.E, $it.E + $it.New.Length)
        }
        $d.Range($it.S, $it.E).Delete() | Out-Null
        if (-not $it.New) { $target = $d.Range($it.S, $it.E) }
      }
    }
    if ($it.NoBold -and $it.New -and $it.Kind -ne 'comment_para') { $target.Font.Bold = 0 }
    if ($it.Comment -and $it.CAt -and $target.Text -ne $it.CAt) {
      # Комментарий точечно: только на фразу cat внутри правки, не на весь блок.
      $sub = $target.Duplicate
      $found = $sub.Find.Execute($it.CAt, $true, $false, $false, $false, $false, $true, 0)
      if (-not $found -or $sub.Start -lt $target.Start -or $sub.End -gt $target.End) { throw "$($it.Tag): фраза cat «$($it.CAt)» не найдена в документе" }
      $target = $sub
    }
    if ($it.Comment) { $d.Comments.Add($target, $it.Comment) | Out-Null }
    Write-Log ("{0}: ok [{1}..{2}]{3}" -f $it.Tag, $it.S, $it.E, $(if ($it.Comment) { ' +comment' } else { '' }))
  }

  if ($undoOpen) { $word.UndoRecord.EndCustomRecord(); $undoOpen = $false }
  if (-not $Live -or $Save) {
    $d.Save()
    Write-Log ("saved: {0}; revisions: {1}; comments: {2}" -f $outFull, $d.Revisions.Count, $d.Comments.Count)
  } else {
    Write-Log ("live, не сохранено: {0}; revisions: {1}; comments: {2}" -f $outFull, $d.Revisions.Count, $d.Comments.Count)
  }
  $saved = $true
}
catch {
  Write-Log ("ERROR: " + $_.Exception.Message)
  $failed = $_
  # Живой документ: сбой посреди правок — откатить уже внесённое, частичного результата не оставлять.
  if ($Live -and $editsStarted -and $d) {
    $undone = $false
    if ($undoOpen) { try { $word.UndoRecord.EndCustomRecord() } catch {}; $undoOpen = $false; try { $undone = [bool]$d.Undo(1) } catch {} }
    if ($undone) { Write-Log 'live: внесённые до сбоя правки отменены' } else { Write-Log 'live: откатить правки не удалось — отменить вручную (Ctrl+Z) или закрыть документ без сохранения' }
  }
}
finally {
  if ($undoOpen) { try { $word.UndoRecord.EndCustomRecord() } catch {} }
  if ($Live) {
    if ($d -and $null -ne $prevTrack) { try { $d.TrackRevisions = $prevTrack; $d.TrackFormatting = $prevTrackFmt } catch {} }
  } elseif ($d) { try { $d.Close([ref]0) } catch {} }
  if ($Author -and $null -ne $savedName) {
    $word.UserName = $savedName
    $word.UserInitials = $savedInitials
    $word.Options.UseLocalUserInfo = $savedLocal
  }
  if ($word) {
    if (-not $Live) { $word.Quit() }
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($word)
  }
  if (-not $List -and -not $Live) {
    if (-not $saved -and $outFull -and (Test-Path -LiteralPath $outFull)) { Remove-Item -LiteralPath $outFull -Force }
  }
  if (-not $List) {
    if ($logFull) { [IO.File]::WriteAllLines($logFull, $logLines, (New-Object Text.UTF8Encoding($true))) }
  }
}
if ($failed) { exit 1 }
