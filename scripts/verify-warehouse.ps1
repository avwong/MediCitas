# Pruebas del warehouse sobre la pila real levantada (PowerShell 7).
#
#   docker compose up --build -d          # con COMPOSE_FILE=docker-compose.olap.yml
#   ./scripts/verify-warehouse.ps1
#
# Cubre, con la API, Keycloak, Airflow, el ETL, Hive Metastore y Spark Thrift
# Server reales (docs/03-etapa2/07-etl-warehouse.md):
#   CA2  crear y cancelar una cita desde la API llega al warehouse al correr el DAG;
#        una reprogramación concilia las dos identidades.
#   CA1  tras reiniciar Hive Metastore y Spark Thrift Server, una sesión nueva
#        consulta las mismas tablas, sin reconstruir nada.
#   CA4  matar de verdad el proceso de `load` en plena publicación deja las
#        consultas bloqueadas; el reintento de Airflow la completa sin perder citas.
#
# Usa la Clínica Demo de la semilla y crea citas nuevas en fechas futuras al
# azar, así que se puede repetir. No borra volúmenes ni datos. Deja el DAG
# como estaba (pausado o activo).
param(
    [switch]$SkipCA4,
    [int]$TimeoutDagSeconds = 900,
    [string]$EnvFile = '.env'
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot

$script:fallas = 0
$script:resultados = [System.Collections.Generic.List[object]]::new()

function Resultado([string]$prueba, [bool]$ok, [string]$detalle) {
    $script:resultados.Add([pscustomobject]@{ Prueba = $prueba; Resultado = $(if ($ok) { 'OK' } else { 'FALLA' }); Detalle = $detalle })
    if (-not $ok) { $script:fallas++ }
    Write-Host ("{0} {1}: {2}" -f $(if ($ok) { '[OK]   ' } else { '[FALLA]' }), $prueba, $detalle)
}

function Valor-Env([string]$nombre, [string]$porDefecto) {
    foreach ($archivo in @($EnvFile, '.env.example')) {
        if (Test-Path -LiteralPath $archivo) {
            $linea = Get-Content -LiteralPath $archivo | Where-Object { $_ -match "^$nombre=" } | Select-Object -Last 1
            if ($linea) { return ($linea -replace "^$nombre=", '').Trim("'", '"') }
        }
    }
    return $porDefecto
}

$puertoApi = Valor-Env 'APP_PORT' '8080'
$puertoKeycloak = Valor-Env 'KEYCLOAK_PORT' '8081'
$puertoAirflow = Valor-Env 'MEDICITAS_AIRFLOW_PORT' '8082'
$api = "http://localhost:$puertoApi/api/v1"
$keycloak = "http://localhost:$puertoKeycloak"
$airflow = "http://localhost:$puertoAirflow"

# Datos de la semilla (Clínica Demo): Dra. Ana Prueba, Consulta general (30 min).
$profesional = 'c1c1c1c1-0000-4000-8000-000000000001'
$servicio = 'd1d1d1d1-0000-4000-8000-000000000001'
$pacientes = @('b1b1b1b1-0000-4000-8000-000000000004', 'b1b1b1b1-0000-4000-8000-000000000005',
               'b1b1b1b1-0000-4000-8000-000000000006')

# ---------------------------------------------------------------------------
# Clientes
# ---------------------------------------------------------------------------

function Sql([string]$consulta) {
    # Una sesión JDBC nueva por consulta, como un consumidor (Superset).
    $salida = docker compose exec -T spark-thrift /opt/spark/bin/beeline `
        -u jdbc:hive2://localhost:10000/medicitas_dw --silent=true --showHeader=true `
        --outputformat=csv2 -e "$consulta;" 2>&1
    $texto = ($salida | ForEach-Object { "$_" }) -join "`n"
    if ($LASTEXITCODE -ne 0 -or $texto -match 'Error:') { throw "SQL: $texto" }
    $lineas = $texto -split "`n" | Where-Object { $_ -and $_ -notmatch '^(Connecting|Connected|Driver|Transaction|Beeline|Closing|WARN|SLF4J)' }
    return @($lineas | ConvertFrom-Csv)
}

function Token-Keycloak([string]$usuario, [string]$clave) {
    $r = Invoke-RestMethod -Method Post -Uri "$keycloak/realms/medicitas/protocol/openid-connect/token" `
        -Body @{ grant_type = 'password'; client_id = 'medicitas-cli'; username = $usuario; password = $clave }
    return $r.access_token
}

function Api([string]$metodo, [string]$ruta, $cuerpo = $null) {
    # Los tokens de Keycloak duran 5 minutos y cada corrida del DAG tarda
    # varios: se pide uno nuevo si el anterior tiene más de 3 minutos.
    if (-not $script:tokenApi -or ((Get-Date) - $script:tokenApiEmitido).TotalMinutes -gt 3) {
        $script:tokenApi = Token-Keycloak 'reception' 'Reception123!'
        $script:tokenApiEmitido = Get-Date
    }
    $param = @{ Method = $metodo; Uri = "$api$ruta"; Headers = @{ Authorization = "Bearer $script:tokenApi" } }
    if ($null -ne $cuerpo) { $param.Body = ($cuerpo | ConvertTo-Json -Compress); $param.ContentType = 'application/json' }
    return Invoke-RestMethod @param
}

function Airflow([string]$metodo, [string]$ruta, $cuerpo = $null) {
    $param = @{ Method = $metodo; Uri = "$airflow/api/v2$ruta"; Headers = @{ Authorization = "Bearer $script:tokenAirflow" } }
    if ($null -ne $cuerpo) { $param.Body = ($cuerpo | ConvertTo-Json -Compress -Depth 5); $param.ContentType = 'application/json' }
    return Invoke-RestMethod @param
}

function Correr-Dag([string]$nombre, [scriptblock]$mientras = $null) {
    $id = "verificacion_${nombre}_" + [guid]::NewGuid().ToString('N').Substring(0, 8)
    Airflow 'POST' '/dags/medicitas_olap/dagRuns' @{
        dag_run_id = $id; logical_date = (Get-Date).ToUniversalTime().ToString('o')
        conf = @{ selector = @{ mode = 'auto' } }
    } | Out-Null
    if ($mientras) { & $mientras $id }
    $limite = (Get-Date).AddSeconds($TimeoutDagSeconds)
    do {
        Start-Sleep -Seconds 5
        $estado = (Airflow 'GET' "/dags/medicitas_olap/dagRuns/$id").state
    } while ($estado -notin @('success', 'failed') -and (Get-Date) -lt $limite)
    return [pscustomobject]@{ Id = $id; Estado = $estado }
}

function Hecho([string]$cita) {
    return Sql "SELECT appointment_id, estado, version_aplicada, cita_original_id FROM fact_cita WHERE appointment_id = '$cita'"
}

function Reservar([string]$paciente, [datetime]$desde) {
    # Busca el primer espacio libre en un día hábil desde `desde` y lo reserva.
    for ($i = 0; $i -lt 30; $i++) {
        $dia = $desde.AddDays($i)
        if ($dia.DayOfWeek -in @('Saturday', 'Sunday')) { continue }
        $fecha = $dia.ToString('yyyy-MM-dd')
        $disponibles = (Api 'GET' "/practitioners/$profesional/availability?service_id=$servicio&date=$fecha").slots
        foreach ($espacio in $disponibles) {
            try {
                $inicio = ([datetime]$espacio.starts_at).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
                return Api 'POST' '/appointments' @{
                    patient_id = $paciente; practitioner_id = $profesional; service_id = $servicio; starts_at = $inicio
                }
            } catch { continue }  # 409: otro paciente lo tomó o el paciente ya tiene cita a esa hora
        }
    }
    throw "No se encontró un espacio libre desde $($desde.ToString('yyyy-MM-dd'))"
}

function Siguiente-Espacio([datetime]$despuesDe) {
    for ($i = 0; $i -lt 30; $i++) {
        $dia = $despuesDe.Date.AddDays($i)
        if ($dia.DayOfWeek -in @('Saturday', 'Sunday')) { continue }
        $disponibles = (Api 'GET' "/practitioners/$profesional/availability?service_id=$servicio&date=$($dia.ToString('yyyy-MM-dd'))").slots
        $libre = $disponibles | Where-Object { ([datetime]$_.starts_at).ToUniversalTime() -gt $despuesDe.ToUniversalTime().AddHours(1) } | Select-Object -First 1
        if ($libre) { return ([datetime]$libre.starts_at).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
    }
    throw 'No hay otro espacio libre para reprogramar'
}

function Contar() {
    $fila = Sql "SELECT count(*) AS citas FROM fact_cita"
    return [int]$fila[0].citas
}

# ---------------------------------------------------------------------------
# Preparación
# ---------------------------------------------------------------------------

try {
    $estadoThrift = docker inspect --format '{{.State.Health.Status}}' (docker compose ps -q spark-thrift) 2>$null
    if ($estadoThrift -ne 'healthy') { throw 'spark-thrift no está healthy: levantar la pila con docker compose up --build -d' }

    $tokenAirflow = Invoke-RestMethod -Method Post -Uri "$airflow/auth/token" -ContentType 'application/json' `
        -Body (@{ username = 'airflow'; password = (Valor-Env 'MEDICITAS_AIRFLOW_ADMIN_PASSWORD' 'airflow_admin_dev') } | ConvertTo-Json)
    $script:tokenAirflow = $tokenAirflow.access_token
    $estabaPausado = (Airflow 'GET' '/dags/medicitas_olap').is_paused
    if ($estabaPausado) { Airflow 'PATCH' '/dags/medicitas_olap' @{ is_paused = $false } | Out-Null }

    # Fechas al azar entre 60 y 300 días adelante: cada corrida usa espacios nuevos.
    $base = (Get-Date).Date.AddDays((Get-Random -Minimum 60 -Maximum 300))

    # Deja el warehouse al día antes de empezar, para medir solo lo que se cambia aquí.
    $previa = Correr-Dag 'previa'
    if ($previa.Estado -ne 'success') { throw "El DAG previo terminó en $($previa.Estado)" }

    # -----------------------------------------------------------------------
    # CA2: crear y cancelar desde la API
    # -----------------------------------------------------------------------
    $antes = Contar
    $cita = Reservar $pacientes[0] $base
    $corrida = Correr-Dag 'ca2_crear'
    $hecho = Hecho $cita.id
    Resultado 'CA2 crear' ($corrida.Estado -eq 'success' -and $hecho.Count -eq 1 -and $hecho[0].estado -eq 'booked') `
        "cita $($cita.id): DAG $($corrida.Estado), warehouse=$($hecho.estado)"
    $versionReservada = [int]$hecho[0].version_aplicada

    Api 'POST' "/appointments/$($cita.id)/cancel" @{ reason = 'Verificación CA2' } | Out-Null
    $corrida = Correr-Dag 'ca2_cancelar'
    $hecho = Hecho $cita.id
    Resultado 'CA2 cancelar' ($corrida.Estado -eq 'success' -and $hecho[0].estado -eq 'cancelled' -and [int]$hecho[0].version_aplicada -gt $versionReservada) `
        "warehouse=$($hecho[0].estado), versión $versionReservada -> $($hecho[0].version_aplicada)"
    $despues = Contar
    Resultado 'CA2 sin duplicados' ($despues -eq $antes + 1) "citas en el warehouse: $antes -> $despues (se esperaba +1)"

    # -----------------------------------------------------------------------
    # CA2: reprogramación y conciliación de identidades
    # -----------------------------------------------------------------------
    $antes = Contar
    $original = Reservar $pacientes[1] $base.AddDays(1)
    Correr-Dag 'ca2_reprogramar_previa' | Out-Null
    $nuevoInicio = Siguiente-Espacio ([datetime]$original.starts_at)
    $nueva = Api 'POST' "/appointments/$($original.id)/reschedule" @{ starts_at = $nuevoInicio }
    $corrida = Correr-Dag 'ca2_reprogramar'
    $hOriginal = Hecho $original.id
    $hNueva = Hecho $nueva.id
    $ok = $corrida.Estado -eq 'success' -and $hOriginal[0].estado -eq 'rescheduled' -and $hNueva.Count -eq 1 `
        -and $hNueva[0].estado -eq 'booked' -and $hNueva[0].cita_original_id -eq $original.id
    Resultado 'CA2 reprogramación' $ok "original=$($hOriginal[0].estado), nueva=$($hNueva[0].estado) apunta a $($hNueva[0].cita_original_id)"
    $despues = Contar
    Resultado 'CA2 reprogramación sin fusionar' ($despues -eq $antes + 2) "citas: $antes -> $despues (se esperaba +2: original y nueva)"

    # -----------------------------------------------------------------------
    # CA1: reinicio de Hive Metastore y Spark Thrift Server
    # -----------------------------------------------------------------------
    $huella = Sql "SELECT count(*) AS citas, sum(version_aplicada) AS versiones, max(lote_id) AS lote FROM fact_cita"
    docker compose restart hive-metastore spark-thrift | Out-Null
    $limite = (Get-Date).AddMinutes(5)
    do {
        Start-Sleep -Seconds 5
        $estadoThrift = docker inspect --format '{{.State.Health.Status}}' (docker compose ps -q spark-thrift) 2>$null
    } while ($estadoThrift -ne 'healthy' -and (Get-Date) -lt $limite)
    $tras = Sql "SELECT count(*) AS citas, sum(version_aplicada) AS versiones, max(lote_id) AS lote FROM fact_cita"
    $tablas = Sql "SHOW TABLES IN medicitas_dw"
    Resultado 'CA1 reinicio' ($estadoThrift -eq 'healthy' -and ($tras[0] | ConvertTo-Json) -eq ($huella[0] | ConvertTo-Json)) `
        "antes: $($huella[0].citas) citas; después: $($tras[0].citas) citas; $($tablas.Count) tablas y vistas registradas"

    # -----------------------------------------------------------------------
    # CA4: matar el proceso de load en plena publicación
    # -----------------------------------------------------------------------
    if (-not $SkipCA4) {
        $antes = Contar
        $cita = Reservar $pacientes[2] $base.AddDays(2)
        $script:observado = [System.Collections.Generic.List[string]]::new()
        $corrida = Correr-Dag 'ca4' {
            param($id)
            $limite = (Get-Date).AddSeconds($TimeoutDagSeconds)
            do {
                Start-Sleep -Milliseconds 300
                # BLOQUEADA en mayúsculas solo aparece como estado del plan de publicación.
                $bloqueada = docker compose exec -T airflow-scheduler sh -c `
                    'grep -l BLOQUEADA /data/warehouse/_control/publicaciones/*.json 2>/dev/null' 2>$null
            } while (-not $bloqueada -and (Get-Date) -lt $limite)
            if (-not $bloqueada) { throw 'No se vio ninguna publicación BLOQUEADA' }
            Start-Sleep -Seconds 1
            docker compose exec -T airflow-scheduler pkill -9 -f 'medicitas_etl load' | Out-Null
            $script:matado = (Get-Date)
            # Mientras queda a medias, una consulta nueva no debe ver resultados parciales:
            # o ve los datos anteriores completos, o la compuerta la rechaza.
            for ($i = 0; $i -lt 12; $i++) {
                try { $script:observado.Add("citas=$(Contar)") } catch { $script:observado.Add($(if ("$_" -match 'publicacion o recuperacion en curso') { 'bloqueado' } else { "error: $_" })) }
                Start-Sleep -Milliseconds 500
            }
        }
        $despues = Contar
        $hecho = Hecho $cita.id
        $estado = Sql "SELECT estado FROM ctl_estado_dw"
        $vistos = $script:observado | Select-Object -Unique
        $parciales = @($vistos | Where-Object { $_ -like 'citas=*' -and $_ -ne "citas=$antes" -and $_ -ne "citas=$($antes + 1)" })
        $intentos = (Airflow 'GET' "/dags/medicitas_olap/dagRuns/$($corrida.Id)/taskInstances/load").try_number
        Resultado 'CA4 bloqueo tras matar load' ($vistos -contains 'bloqueado' -and $parciales.Count -eq 0) ("visto: " + ($vistos -join ', '))
        Resultado 'CA4 recuperación' ($corrida.Estado -eq 'success' -and $hecho.Count -eq 1 -and $estado[0].estado -eq 'DISPONIBLE' -and $despues -eq $antes + 1) `
            "DAG $($corrida.Estado) con $intentos intentos de load; citas $antes -> $despues; nueva=$($hecho.estado); ctl_estado_dw=$($estado[0].estado)"
    }
}
catch {
    Resultado 'ejecución' $false "$_"
}
finally {
    if ($estabaPausado -and $script:tokenAirflow) {
        try { Airflow 'PATCH' '/dags/medicitas_olap' @{ is_paused = $true } | Out-Null } catch { }
    }
    Pop-Location
}

Write-Host ''
$script:resultados | Format-Table -AutoSize -Wrap
if ($script:fallas) { Write-Host "$($script:fallas) comprobaciones fallaron."; exit 1 }
Write-Host 'Todas las comprobaciones del warehouse pasaron.'
exit 0
