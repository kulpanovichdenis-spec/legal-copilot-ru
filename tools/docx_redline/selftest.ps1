# Самопроверка apply_ops.ps1 + verify.ps1 на обезличенном примере (example/): сборка образца, редлайн, сверка
# авторов, счёта w:ins/w:del/комментариев и итогового текста. Нужны Word и python-docx.
# Запуск: powershell -NoProfile -ExecutionPolicy Bypass -File tools/docx_redline/selftest.ps1
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false) } catch {}
$here = $PSScriptRoot
$work = Join-Path ([IO.Path]::GetTempPath()) ("redline-selftest-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
$problems = New-Object System.Collections.Generic.List[string]
function Assert-That([bool]$cond, [string]$what) { if (-not $cond) { $problems.Add($what) } }
try {
  $sample = Join-Path $work 'sample.docx'
  $result = Join-Path $work 'sample rev1 (редлайн).docx'
  python (Join-Path $here 'example\make_sample.py') $sample
  if ($LASTEXITCODE -ne 0) { throw 'make_sample.py завершился с ошибкой' }
  & (Join-Path $here 'apply_ops.ps1') -Src $sample -Out $result -OpsPath (Join-Path $here 'example\ops.json') -Author 'Selftest Author' | Out-Null
  if ($LASTEXITCODE -ne 0) { throw 'apply_ops.ps1 завершился с ошибкой' }
  $report = (& (Join-Path $here 'verify.ps1') -Docx $result) -join "`n"

  Assert-That ($report -match 'author: Selftest Author / ins = 7') 'ins автора != 7 (вставка с комментарием по cat делится на два w:ins)'
  Assert-That ($report -match 'author: Selftest Author / del = 6') 'del автора != 6'
  Assert-That ($report -match 'author: Selftest Author / comment = 5') 'комментариев автора != 5'
  Assert-That ($report -match 'author: Контрагент / ins = 1') 'чужое исправление потеряно'
  foreach ($must in '30 (тридцати)', 'товар надлежащего качества в порядке', 'с даты списания денежных средств',
                    '[2.] За просрочку оплаты Покупатель уплачивает неустойку в размере 0,1 %',
                    'исполнения обязательств в натуре.', 'Покупатель: [НАИМЕНОВАНИЕ ПОКУПАТЕЛЯ]', '(редакция Поставщика)') {
    Assert-That ($report.Contains($must)) "нет в итоговом тексте: $must"
  }
  # Поле cat: комментарий стоит только на фразе, а не на всей замене.
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $zip = [IO.Compression.ZipFile]::OpenRead($result)
  try { $xml = (New-Object IO.StreamReader($zip.GetEntry('word/document.xml').Open())).ReadToEnd() } finally { $zip.Dispose() }
  $spans = [regex]::Matches($xml, '<w:commentRangeStart w:id="(\d+)"/>(.*?)<w:commentRangeEnd w:id="\1"/>', 'Singleline') |
    ForEach-Object { ([regex]::Matches($_.Groups[2].Value, '<w:t[^>]*>([^<]*)</w:t>') | ForEach-Object { $_.Groups[1].Value }) -join '' }
  Assert-That ($spans -contains 'в натуре') 'комментарий с cat не сужен до фразы «в натуре»'
  foreach ($gone in '90 (девяноста)', 'в одностороннем порядке', 'с даты зачисления') {
    Assert-That (-not $report.Contains($gone)) "осталось в итоговом тексте: $gone"
  }

  # BL-050: новый пункт после абзаца и дописывание текста после «4.2.<Tab>» — формат номера и текста как у соседних пунктов.
  $result2 = Join-Path $work 'sample rev2 (новые пункты).docx'
  & (Join-Path $here 'apply_ops.ps1') -Src $sample -Out $result2 -OpsPath (Join-Path $here 'example\ops-new-points.json') -Author 'Selftest Author' | Out-Null
  if ($LASTEXITCODE -ne 0) { throw 'apply_ops.ps1 (новые пункты) завершился с ошибкой' }
  $report2 = (& (Join-Path $here 'verify.ps1') -Docx $result2) -join "`n"
  foreach ($must in 'Уведомление считается полученным в день доставки.', 'Новый текст пункта.',
                    '[4.] Стороны освобождаются от ответственности') {
    Assert-That ($report2.Contains($must)) "rev2: нет в итоговом тексте: $must"
  }
  Assert-That (-not $report2.Contains('Старый текст пункта.')) 'rev2: осталось «Старый текст пункта.»'
  $zip = [IO.Compression.ZipFile]::OpenRead($result2)
  try { $xml2 = (New-Object IO.StreamReader($zip.GetEntry('word/document.xml').Open())).ReadToEnd() } finally { $zip.Dispose() }
  $runs = [regex]::Matches($xml2, '<w:r>.*?</w:r>|<w:r [^>]*>.*?</w:r>', 'Singleline') | ForEach-Object {
    [pscustomobject]@{
      Text = ([regex]::Matches($_.Value, '<w:(?:t|delText)[^>]*>([^<]*)</w:(?:t|delText)>') | ForEach-Object { $_.Groups[1].Value }) -join ''
      Size = ([regex]::Match($_.Value, '<w:sz w:val="(\d+)"')).Groups[1].Value
    }
  }
  $numRuns = @($runs | Where-Object { $_.Text -eq '4.1.1.' })
  Assert-That ($numRuns.Count -ge 1 -and -not ($numRuns | Where-Object { $_.Size -ne '17' })) 'rev2: номер нового пункта не в формате номера (8,5 пт)'
  foreach ($txt in 'Уведомление считается полученным', 'Новый текст пункта.') {
    $hit = @($runs | Where-Object { $_.Text.Contains($txt) })
    Assert-That ($hit.Count -ge 1 -and -not ($hit | Where-Object { $_.Size -notin '', '22' })) "rev2: «$txt» не в формате текста пункта (11 пт, без явного размера — по умолчанию)"
  }
  $spans2 = [regex]::Matches($xml2, '<w:commentRangeStart w:id="(\d+)"/>(.*?)<w:commentRangeEnd w:id="\1"/>', 'Singleline') |
    ForEach-Object { ([regex]::Matches($_.Groups[2].Value, '<w:t[^>]*>([^<]*)</w:t>') | ForEach-Object { $_.Groups[1].Value }) -join '' }
  Assert-That (-not ($spans2 | Where-Object { $_.Contains('Уведомление считается') })) 'rev2: комментарий к п. 4.1 захватил новый пункт'

  # BL-048: выходной файл открыт в Word (занят) — при -Overwrite сохраняется следующая свободная редакция, без ошибки.
  $lock = [IO.File]::Open($result, 'Open', 'ReadWrite', 'None')
  try {
    $msg = & (Join-Path $here 'apply_ops.ps1') -Src $sample -Out $result -OpsPath (Join-Path $here 'example\ops.json') -Overwrite -Author 'Selftest Author' | Out-String
    $code = $LASTEXITCODE
  } finally { $lock.Close() }
  Assert-That ($code -eq 0) 'занятый выход: apply_ops завершился с ошибкой'
  $mm = [regex]::Match($msg, 'Сохраняю как: (.+?\.docx)')
  Assert-That $mm.Success 'занятый выход: нет сообщения «Сохраняю как»'
  if ($mm.Success) {
    $alt = $mm.Groups[1].Value
    Assert-That (($alt -ne $result) -and (Test-Path -LiteralPath $alt) -and ([IO.Path]::GetFileName($alt) -match 'rev\d+')) "занятый выход: свободная редакция не создана ($alt)"
  }
} finally {
  Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
if ($problems.Count) { $problems | ForEach-Object { "FAIL: $_" }; exit 1 }
'selftest: PASS'
