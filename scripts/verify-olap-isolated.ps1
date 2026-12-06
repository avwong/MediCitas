# PowerShell 7. Arranca la composición real; elimina únicamente su proyecto aleatorio.
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$testProject = 'medicitas-infra-check-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$testConfigPath = Join-Path ([IO.Path]::GetTempPath()) "$testProject.json"
$started = Get-Date
$previousComposeProfiles = $env:COMPOSE_PROFILES
$env:COMPOSE_PROFILES = 'airflow'
function Invoke-Compose {
    & docker compose -p $testProject -f $testConfigPath --profile airflow @args
    if ($LASTEXITCODE -ne 0) { throw "Compose falló: $($args -join ' ')" }
}
function Wait-Services {
    # Consulta los healthchecks sin volver a ejecutar inicializadores.
    $deadline = (Get-Date).AddMinutes(4)
    do {
        $containers = docker compose -p $testProject -f $testConfigPath ps --all --format json |
            ForEach-Object { $_ | ConvertFrom-Json }
        if ($LASTEXITCODE -ne 0) { throw 'No se pudo consultar Compose' }
        $runtime = @('postgres','redis','keycloak','proxy','tenancy','agenda','expediente','audit',
                     'airflow-postgres','airflow-api','airflow-scheduler','airflow-dag-processor')
        if (@($containers | Where-Object { $_.Service -in $runtime }).Count -ne $runtime.Count) {
            throw 'Faltan servicios de ejecución en la composición'
        }
        $bad = @($containers | Where-Object {
            ($_.State -eq 'exited' -and ($_.ExitCode -ne 0 -or $_.Service -in $runtime)) -or $_.Health -eq 'unhealthy'
        })
        if ($bad.Count) { throw "Servicios fallidos: $($bad.Service -join ', ')" }
        $waiting = @($containers | Where-Object {
            $_.State -ne 'exited' -and ($_.State -ne 'running' -or $_.Health -eq 'starting')
        })
        if (-not $waiting.Count) { return }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    throw 'Servicios sin estar listos dentro del plazo'
}
Push-Location $repoRoot
try {
    $config = docker compose -f docker-compose.yml --env-file .env.example --profile airflow config --format json |
        ConvertFrom-Json -AsHashtable
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo resolver la composición de producción' }
    $config.name = $testProject
    foreach ($entry in $config.services.GetEnumerator()) {
        $entry.Value.Remove('container_name')
        $entry.Value.Remove('ports')
        if ($entry.Value.ContainsKey('build')) { $entry.Value.image = "${testProject}-$($entry.Key):test" }
        if ($entry.Key.StartsWith('airflow-') -and $entry.Value.ContainsKey('environment')) {
            $entry.Value.environment.MEDICITAS_SCHEDULE = 'None'
        }
    }
    foreach ($network in $config.networks.Values) { $network.Remove('name') }
    foreach ($volume in $config.volumes.Values) { $volume.Remove('name') }
    # Mismo runtime/volúmenes, más el comprobador de solo este proyecto.
    $probe = $config.services['airflow-scheduler'] | ConvertTo-Json -Depth 100 | ConvertFrom-Json -AsHashtable
    $probe.Remove('healthcheck')
    $probe.Remove('depends_on')
    $probe.profiles = @('check')
    $probe.environment.MEDICITAS_AIRFLOW_ADMIN_PASSWORD =
        $config.services['airflow-init'].environment.MEDICITAS_AIRFLOW_ADMIN_PASSWORD
    $probe.environment.KEYCLOAK_ADMIN_PASSWORD =
        $config.services['keycloak'].environment.KC_BOOTSTRAP_ADMIN_PASSWORD
    $probe.volumes += @{type='bind'; source=(Join-Path $repoRoot 'tests/infra'); target='/checks'; read_only=$true}
    $probe.command = @('python', '/checks/check.py')
    $config.services['infra-check'] = $probe
    $config | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath $testConfigPath -Encoding utf8
    Write-Host "Proyecto aislado: $testProject"
    Invoke-Compose up --build -d
    Wait-Services
    Invoke-Compose run --rm --no-deps infra-check python /checks/check.py initial
    # Mutación de negocio real; el trigger produce versión 2 y updated_at.
    $mutation = "UPDATE appointments SET status='cancelled',closed_by='infra-check',closed_at=clock_timestamp(),cancellation_reason='Prueba sintetica' WHERE id=(SELECT id FROM appointments WHERE status='booked' ORDER BY id LIMIT 1);"
    Invoke-Compose exec -T postgres psql -X -U postgres -d agenda_db -v ON_ERROR_STOP=1 -c $mutation
    Invoke-Compose run --rm --no-deps infra-check python /checks/check.py incremental
    Invoke-Compose run --rm --no-deps infra-check python /checks/check.py snapshot
    # Baja sin -v: demuestra persistencia al recrear contenedores y red.
    Invoke-Compose down
    Invoke-Compose up -d
    Wait-Services
    Invoke-Compose run --rm --no-deps infra-check python /checks/check.py restored
    Write-Host "OLAP_INFRA_OK seconds=$([math]::Round(((Get-Date)-$started).TotalSeconds, 3))"
}
finally {
    if (Test-Path -LiteralPath $testConfigPath) {
        docker compose -p $testProject -f $testConfigPath --profile airflow --profile check down --volumes
        if ($LASTEXITCODE -ne 0) { Write-Warning "Revisar limpieza del proyecto $testProject" }
        Remove-Item -LiteralPath $testConfigPath
    }
    if ($null -eq $previousComposeProfiles) { Remove-Item Env:COMPOSE_PROFILES -ErrorAction SilentlyContinue }
    else { $env:COMPOSE_PROFILES = $previousComposeProfiles }
    Pop-Location
}
