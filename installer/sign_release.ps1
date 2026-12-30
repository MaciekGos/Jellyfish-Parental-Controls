param(
    [string]$Directory,
    [string]$FilePath
)

$ErrorActionPreference = 'Stop'
$subject = 'CN=Jellyfish MG Software (AG SHARE IT)'
$codeSigningOid = '1.3.6.1.5.5.7.3.3'
$certificate = Get-ChildItem 'Cert:\CurrentUser\My' |
    Where-Object {
        $_.Subject -eq $subject -and
        $_.HasPrivateKey -and
        $_.NotAfter -gt (Get-Date) -and
        ($_.EnhancedKeyUsageList | Where-Object {
            $_.ObjectId -eq $codeSigningOid
        }).Count -gt 0
    } |
    Sort-Object NotAfter -Descending |
    Select-Object -First 1

if (-not $certificate) {
    throw "No valid code-signing certificate found in CurrentUser\My for $subject"
}

$targets = @()
if ($FilePath) {
    $targets += Get-Item -LiteralPath $FilePath
}
if ($Directory) {
    $targets += Get-ChildItem -LiteralPath $Directory -Filter '*.exe' -File -Recurse
}
if ($targets.Count -eq 0) {
    throw 'No executable files were selected for signing'
}

foreach ($target in $targets) {
    $current = Get-AuthenticodeSignature -FilePath $target.FullName
    if ($current.SignerCertificate -and
        $current.SignerCertificate.Thumbprint -eq $certificate.Thumbprint -and
        $current.Status -ne 'HashMismatch') {
        Write-Host "Already signed: $($target.FullName)"
        continue
    }

    $result = Set-AuthenticodeSignature -FilePath $target.FullName `
        -Certificate $certificate -HashAlgorithm SHA256
    $verified = Get-AuthenticodeSignature -FilePath $target.FullName
    if (-not $verified.SignerCertificate -or
        $verified.SignerCertificate.Thumbprint -ne $certificate.Thumbprint -or
        $verified.Status -eq 'HashMismatch' -or
        $verified.Status -eq 'NotSigned') {
        throw "Signature verification failed for $($target.FullName): $($verified.StatusMessage)"
    }
    Write-Host "Signed: $($target.FullName) [$($verified.Status)]"
}
