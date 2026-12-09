# Windows PowerShell version of create_secrets.sh. Values are typed in, never stored in files or git.
$ErrorActionPreference = "Stop"
$NS = "idea-validator"
kubectl get ns $NS 2>$null | Out-Null; if ($LASTEXITCODE -ne 0) { kubectl create ns $NS }
$groq = Read-Host "Groq API key (gsk_...)" -AsSecureString
$groqPlain = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($groq))
$gh = Read-Host "GitHub token (optional, Enter to skip)"
function RandHex($n) { $b = New-Object byte[] $n; [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); -join ($b | ForEach-Object { '{0:x2}' -f $_ }) }
kubectl -n $NS get secret db-secret 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
  $pg = RandHex 16
  kubectl -n $NS create secret generic db-secret --from-literal=POSTGRES_USER=ideas --from-literal=POSTGRES_DB=ideas `
    --from-literal=POSTGRES_PASSWORD=$pg --from-literal=DATABASE_URL="postgresql://ideas:$pg@postgres:5432/ideas"
} else { Write-Host "db-secret exists, keeping it" }
kubectl -n $NS get secret app-secret 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { kubectl -n $NS create secret generic app-secret --from-literal=JWT_SECRET=(RandHex 32) }
kubectl -n $NS delete secret llm-secret --ignore-not-found | Out-Null
kubectl -n $NS create secret generic llm-secret --from-literal=API_KEY=$groqPlain --from-literal=GITHUB_TOKEN=$gh
Write-Host "secrets created in $NS"
