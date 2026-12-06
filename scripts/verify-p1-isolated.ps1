# Ejecuta el verificador existente con recursos y credenciales de prueba.
# No lee .env ni reutiliza contenedores, imágenes o volúmenes del desarrollo.
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$testProject = 'medicitas-e2-check-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$testConfigPath = Join-Path ([IO.Path]::GetTempPath()) "$testProject.json"
$previousComposeFile = $env:COMPOSE_FILE
$previousComposeProject = $env:COMPOSE_PROJECT_NAME
$previousComposeProfiles = $env:COMPOSE_PROFILES
$env:COMPOSE_PROFILES = 'oltp'
Push-Location $repoRoot
try {
    # Especificar -f evita heredar otro COMPOSE_FILE del llamador.
    $testConfig = docker compose -f docker-compose.yml --env-file .env.example --profile test config --format json | ConvertFrom-Json -AsHashtable
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo resolver Compose con .env.example' }
    $testConfig.name = $testProject
    foreach ($entry in $testConfig.services.GetEnumerator()) {
        $entry.Value.Remove('container_name')
        if ($entry.Value.ContainsKey('build')) {
            $entry.Value.image = "${testProject}-$($entry.Key):test"
        }
        # Las pruebas llaman a la API y a Keycloak por la red interna.
        # No se necesitan puertos del host para esta ejecución.
        $entry.Value.Remove('ports')
    }
    foreach ($network in $testConfig.networks.Values) { $network.Remove('name') }
    foreach ($volume in $testConfig.volumes.Values) { $volume.Remove('name') }
    $testConfig | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath $testConfigPath -Encoding utf8
    $env:COMPOSE_FILE = $testConfigPath
    $env:COMPOSE_PROJECT_NAME = $testProject
    Write-Host "Proyecto de prueba: $testProject"
    & "$PSScriptRoot/verify-p1.ps1"
}
finally {
    if (Test-Path -LiteralPath $testConfigPath) {
        # Solo el proyecto aleatorio creado arriba, nunca el entorno de trabajo.
        docker compose -p $testProject -f $testConfigPath down --volumes
        Remove-Item -LiteralPath $testConfigPath
    }
    if ($null -eq $previousComposeFile) { Remove-Item Env:COMPOSE_FILE -ErrorAction SilentlyContinue }
    else { $env:COMPOSE_FILE = $previousComposeFile }
    if ($null -eq $previousComposeProject) { Remove-Item Env:COMPOSE_PROJECT_NAME -ErrorAction SilentlyContinue }
    else { $env:COMPOSE_PROJECT_NAME = $previousComposeProject }
    if ($null -eq $previousComposeProfiles) { Remove-Item Env:COMPOSE_PROFILES -ErrorAction SilentlyContinue }
    else { $env:COMPOSE_PROFILES = $previousComposeProfiles }
    Pop-Location
}
