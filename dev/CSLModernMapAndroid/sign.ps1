$ErrorActionPreference = 'Stop'
$keys = Join-Path $env:ANDROID_USER_HOME 'cmm-signing'
$store = Join-Path $keys 'cmm.p12'
$password = Join-Path $keys 'password.dpapi'
$expected = '1a1bc5c5ae443cd885b23b290b3501a9020fbb74799b62769529fb9b1dd6f7b1'
$release = Join-Path $PSScriptRoot 'app/build/outputs/apk/release'
$unsigned = Join-Path $release 'app-release-unsigned.apk'
$candidate = Join-Path $release 'CMM.pending.apk'
if (!(Test-Path -LiteralPath $store) -or !(Test-Path -LiteralPath $password)) {
    throw "CMM release signing files missing in $keys"
}
$secret = Get-Content -LiteralPath $password -Raw | ConvertTo-SecureString
try {
    $env:CMM_SIGN_PASS = [System.Net.NetworkCredential]::new('', $secret).Password
    apksigner.bat sign --ks $store --ks-key-alias cmm --ks-pass env:CMM_SIGN_PASS --v4-signing-enabled false --out $candidate $unsigned
    if ($LASTEXITCODE) { throw 'APK signing failed' }
} finally {
    Remove-Item Env:CMM_SIGN_PASS -ErrorAction SilentlyContinue
    $secret.Dispose()
}
$report = apksigner.bat verify --print-certs $candidate
if ($LASTEXITCODE -or $report -notcontains "Signer #1 certificate SHA-256 digest: $expected") {
    throw 'Invalid APK signature or unexpected CMM signing certificate'
}
Move-Item -LiteralPath $candidate -Destination (Join-Path $release 'CMM.apk') -Force
Write-Output "Verified CMM.apk signing certificate SHA-256 $expected"
