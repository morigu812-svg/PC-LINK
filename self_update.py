"""Download and verify a Windows preview before replacing the closed executable."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

API = 'https://api.github.com/repos/morigu812-svg/PC-LINK/releases?per_page=20'
ASSET = 'PC-LINK-Windows-x64.exe'
MAX_SIZE = 250 * 1024 * 1024


def latest_windows_release(releases, current_run):
    candidates = []
    for release in releases:
        match = re.fullmatch(r'preview-(\d+)-(\d+)', release.get('tag_name', ''))
        if not match or release.get('draft') or int(match[1]) <= current_run:
            continue
        assets = {asset.get('name'): asset for asset in release.get('assets', [])}
        if ASSET in assets and 'SHA256SUMS.txt' in assets:
            candidates.append((int(match[1]), release, assets))
    return max(candidates, key=lambda item: item[0]) if candidates else None


def expected_hash(manifest):
    for line in manifest.splitlines():
        match = re.fullmatch(r'([0-9a-fA-F]{64})\s+\*?' + re.escape(ASSET), line.strip())
        if match:
            return match[1].lower()
    raise ValueError('更新ファイルの検証情報がありません。')


def open_url(url):
    return urlopen(Request(url, headers={'User-Agent': 'PC-LINK-updater', 'Accept': 'application/vnd.github+json'}), timeout=30)


def download_verified(current_run, progress=lambda _: None):
    with open_url(API) as response:
        releases = json.load(response)
    selected = latest_windows_release(releases, current_run)
    if not selected:
        return None
    run, release, assets = selected
    asset = assets[ASSET]
    if not 0 < asset.get('size', 0) <= MAX_SIZE:
        raise ValueError('更新ファイルのサイズが不正です。')
    progress('更新ファイルを確認しています…')
    with open_url(assets['SHA256SUMS.txt']['browser_download_url']) as response:
        checksum = expected_hash(response.read(4096).decode('ascii'))
    folder = Path(tempfile.mkdtemp(prefix='pc-link-update-'))
    staged = folder / ASSET
    digest = hashlib.sha256()
    received = 0
    progress('更新ファイルをダウンロードしています…')
    with open_url(asset['browser_download_url']) as response, staged.open('wb') as output:
        while chunk := response.read(1024 * 1024):
            received += len(chunk)
            if received > MAX_SIZE:
                raise ValueError('更新ファイルが大きすぎます。')
            digest.update(chunk)
            output.write(chunk)
    if received != asset['size'] or digest.hexdigest() != checksum:
        staged.unlink(missing_ok=True)
        raise ValueError('更新ファイルの検証に失敗しました。')
    return run, staged


UPDATER = r'''param([int]$OldPid,[string]$Target,[string]$Staged)
$ErrorActionPreference = 'Stop'
try {
  for ($i=0; $i -lt 120; $i++) {
    if (-not (Get-Process -Id $OldPid -ErrorAction SilentlyContinue)) { break }
    Start-Sleep -Milliseconds 500
  }
  if (Get-Process -Id $OldPid -ErrorAction SilentlyContinue) { throw 'Old app did not exit' }
  $backup = "$Target.previous"
  if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Force }
  Move-Item -LiteralPath $Target -Destination $backup
  try { Move-Item -LiteralPath $Staged -Destination $Target }
  catch { Move-Item -LiteralPath $backup -Destination $Target; throw }
  $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
  Start-Process -FilePath $Target
} catch {
  Add-Type -AssemblyName System.Windows.Forms
  [System.Windows.Forms.MessageBox]::Show('更新に失敗しました。PC-LINKを再起動してください。','PC-LINK') | Out-Null
}
'''


def start_installer(staged, current_exe):
    target = Path(current_exe).resolve(strict=True)
    if target.suffix.lower() != '.exe' or not staged.is_file():
        raise ValueError('更新先のアプリを確認できません。')
    # Fail before closing the app if its directory cannot be written.
    probe = target.parent / '.pc-link-update-probe'
    probe.write_bytes(b'')
    probe.unlink()
    script = staged.parent / 'apply-update.ps1'
    script.write_text(UPDATER, encoding='utf-8-sig')
    subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden',
                      '-ExecutionPolicy', 'Bypass', '-File', str(script), str(os.getpid()),
                      str(target), str(staged)], creationflags=subprocess.CREATE_NO_WINDOW,
                      env={**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'})
