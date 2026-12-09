# Start Jenkins in Docker Desktop, on the minikube network, with a kubeconfig that reaches the cluster.
# Run from the repository root in PowerShell:  .\jenkins\start-jenkins.ps1
$ErrorActionPreference = "Stop"
docker build -t scd-jenkins -f jenkins/Dockerfile .
docker volume create jenkins_home | Out-Null

# kubeconfig with certificates inlined, pointed at the minikube container by name (same docker network).
$kc = minikube kubectl -- config view --flatten --minify
$kc = $kc -replace 'server: https://127\.0\.0\.1:\d+', 'server: https://minikube:8443'
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.scd" | Out-Null
$kc | Set-Content -Encoding ascii "$env:USERPROFILE\.scd\kubeconfig"

docker rm -f jenkins 2>$null | Out-Null
docker run -d --name jenkins --restart unless-stopped `
  --network minikube `
  -p 8085:8080 -p 50000:50000 `
  -u root `
  -v jenkins_home:/var/jenkins_home `
  -v /var/run/docker.sock:/var/run/docker.sock `
  -v "$env:USERPROFILE\.scd\kubeconfig:/var/jenkins_home/.kube/config:ro" `
  -e KUBECONFIG=/var/jenkins_home/.kube/config `
  scd-jenkins
Start-Sleep 20
Write-Host "Jenkins: http://localhost:8085"
Write-Host "Initial admin password:"
docker exec jenkins cat /var/jenkins_home/secrets/initialAdminPassword
