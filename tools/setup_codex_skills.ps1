[CmdletBinding()]
param()

# Links the canonical skills/ folder to the places where runners look for skills:
# .agents/skills (Codex) and .claude/skills (Claude Code).

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$skillsRoot = (Resolve-Path -LiteralPath (Join-Path $repoRoot "skills")).Path

function Set-SkillsLink {
    param(
        [Parameter(Mandatory = $true)]
        [string]$RunnerDir
    )

    $parent = Join-Path $repoRoot $RunnerDir
    $linkPath = Join-Path $parent "skills"

    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent | Out-Null
    }

    if (Test-Path -LiteralPath $linkPath) {
        $item = Get-Item -LiteralPath $linkPath -Force
        $target = @($item.Target)[0]
        if ($item.LinkType -notin @("Junction", "SymbolicLink") -or -not $target) {
            throw "$linkPath уже существует и не является ссылкой. Удалите или переместите его вручную после проверки."
        }

        # The project folder was moved or renamed: the link is dangling and holds no data.
        if (-not (Test-Path -LiteralPath $target)) {
            [System.IO.Directory]::Delete($linkPath)
            New-Item -ItemType Junction -Path $linkPath -Target $skillsRoot | Out-Null
            Write-Output "OK: relinked $linkPath -> $skillsRoot"
            return
        }

        $resolvedTarget = (Resolve-Path -LiteralPath $target).Path
        if ($resolvedTarget -ne $skillsRoot) {
            throw "$linkPath указывает на $resolvedTarget, ожидалось $skillsRoot. Скрипт ничего не заменил."
        }

        Write-Output "OK: link already points to skills: $linkPath"
        return
    }

    New-Item -ItemType Junction -Path $linkPath -Target $skillsRoot | Out-Null
    Write-Output "OK: created $linkPath -> $skillsRoot"
}

Set-SkillsLink -RunnerDir ".agents"
Set-SkillsLink -RunnerDir ".claude"
