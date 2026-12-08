# Build Copilot libraries and Ogma from the pinned checkout (tools/ogma, see VERSIONS.md).
# Log: build/ogma_build.log
$ErrorActionPreference = 'Continue'
$env:GHCUP_INSTALL_BASE_PREFIX = 'C:\'
$env:GHCUP_MSYS2 = 'C:\ghcup\msys64'
$env:Path = 'C:\ghcup\bin;C:\cabal\bin;' + $env:Path

$root = Split-Path -Parent $PSScriptRoot
$log = Join-Path $root 'build\ogma_build.log'
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null

function Write-Step($msg) { "`n===== $(Get-Date -Format s) $msg" | Out-File $log -Append -Encoding utf8 }

Set-Location (Join-Path $PSScriptRoot 'ogma')
Write-Step 'cabal update'
cabal update *>> $log

# Packages with ./configure scripts (e.g. network) need MSYS2's sh and the clang64 toolchain.
# This is the configuration GHCup's bootstrap normally writes.
Write-Step 'cabal user-config (MSYS2 paths)'
cabal user-config update -a "extra-include-dirs: C:\ghcup\msys64\clang64\include" `
    -a "extra-lib-dirs: C:\ghcup\msys64\clang64\lib" `
    -a "extra-prog-path: C:\ghcup\bin, C:\cabal\bin, C:\ghcup\msys64\clang64\bin, C:\ghcup\msys64\usr\bin" *>> $log

Write-Step 'cabal install --lib copilot*'
cabal install --lib copilot copilot-core copilot-c99 copilot-language copilot-theorem `
    copilot-libraries copilot-interpreter copilot-prettyprinter *>> $log

Write-Step 'cabal install ogma-cli:ogma'
cabal install ogma-cli:ogma --installdir C:\cabal\bin --install-method=copy --overwrite-policy=always *>> $log

Write-Step "done, exit code $LASTEXITCODE"
