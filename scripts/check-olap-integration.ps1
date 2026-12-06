# Solo resuelve configuración: no construye imágenes ni inicia/modifica servicios.
# Código 2: entrega/configuración pendiente. Código 1: configuración inválida.
param([string]$EnvFile = '.env.example')
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    docker compose -f docker-compose.yml --env-file $EnvFile --profile airflow config --quiet
    if ($LASTEXITCODE -ne 0) { throw 'La composición actual no es válida' }
    Write-Host 'OK: la composición actual de OLTP, extractor y Airflow sigue siendo válida.'

    $required = @('docker-compose.warehouse.yml', 'docker-compose.superset.yml')
    $missing = @($required | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) })
    if ($missing.Count) {
        Write-Host "PENDIENTE: recibir $($missing -join ', ')."
        Write-Host 'Conservar el arranque actual; la conexión completa todavía no puede activarse.'
        exit 2
    }

    # Se captura JSON en memoria, sin imprimir credenciales ni escribir un archivo resuelto.
    $resolved = docker compose -f docker-compose.olap.yml --env-file $EnvFile --profile airflow config --format json
    if ($LASTEXITCODE -ne 0) { throw 'Los componentes entregados no componen; revisar rutas y recursos compartidos' }
    $config = ($resolved -join "`n") | ConvertFrom-Json -AsHashtable
    $scheduler = $config.services['airflow-scheduler']
    $missingCommands = @()
    foreach ($stage in @('TRANSFORM', 'VALIDATE', 'LOAD')) {
        $variable = "MEDICITAS_${stage}_COMMAND"
        $value = $scheduler.environment[$variable]
        if ([string]::IsNullOrWhiteSpace($value)) {
            $missingCommands += $variable
            continue
        }
        try { $command = ConvertFrom-Json -InputObject $value -NoEnumerate }
        catch { throw "$variable debe contener un arreglo JSON de argumentos" }
        if ($command -isnot [array] -or $command.Count -eq 0 -or
            @($command | Where-Object { $_ -isnot [string] -or $_.Length -eq 0 }).Count) {
            throw "$variable debe contener un arreglo JSON de argumentos no vacíos"
        }
    }
    if ($missingCommands.Count) {
        Write-Host "PENDIENTE: configurar los ejecutables reales en $($missingCommands -join ', ')."
        exit 2
    }
    Write-Host 'OK: archivos Compose y comandos configurados; falta probar ejecución real, permisos y publicación.'
}
finally {
    Pop-Location
}
