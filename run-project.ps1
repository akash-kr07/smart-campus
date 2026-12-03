$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$appUrl = "http://127.0.0.1:8000/admin-login.html"
$healthUrl = "http://127.0.0.1:8000/api/health"
$apiUrl = "http://127.0.0.1:8000/"
$mysqlPort = if ($env:SCMS_MYSQL_PORT) { [int]$env:SCMS_MYSQL_PORT } else { 3307 }

function Open-Chrome {
    $chrome = Get-Command chrome.exe -ErrorAction SilentlyContinue
    $chromePath = if ($chrome) { $chrome.Source } else { $null }

    if (-not $chromePath) {
        $chromeCandidates = @(
            (Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"),
            (Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe"),
            (Join-Path $env:LOCALAPPDATA "Google\Chrome\Application\chrome.exe")
        )
        $chromePath = $chromeCandidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    }

    if (-not $chromePath) {
        throw "Google Chrome was not found. Install Chrome, then run this launcher again."
    }

    Start-Process -FilePath $chromePath -ArgumentList $appUrl
}

$existingResponse = $null
$existingHealth = $null
try {
    $existingResponse = Invoke-WebRequest -UseBasicParsing -Uri $apiUrl -TimeoutSec 2
} catch {
    $existingResponse = $null
}

if ($existingResponse) {
    try {
        $existingHealth = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
    } catch {
        $existingHealth = $null
    }
    if ($existingHealth -and $existingHealth.backend -eq "flask" -and $existingHealth.database -eq "mysql") {
        Open-Chrome
        Write-Host "Smart Campus Flask + MySQL is already running. Opened Chrome at $appUrl"
        exit 0
    }

    throw "Port 8000 is in use by another server. Close the old server.py process, then run this launcher again."
}

$mysqlClient = New-Object System.Net.Sockets.TcpClient
try {
    $connection = $mysqlClient.BeginConnect("127.0.0.1", $mysqlPort, $null, $null)
    if (-not $connection.AsyncWaitHandle.WaitOne(2000)) {
        throw "XAMPP MySQL is not responding."
    }
    $mysqlClient.EndConnect($connection)
} catch {
    throw "XAMPP MySQL is not available on port $mysqlPort. Start MySQL in the XAMPP Control Panel."
} finally {
    $mysqlClient.Close()
}

$python = Get-Command python -ErrorAction SilentlyContinue
$pythonArguments = @("-u", "app.py")
if (-not $python) {
    $python = Get-Command py -ErrorAction SilentlyContinue
    $pythonArguments = @("-3", "-u", "app.py")
}
if (-not $python) {
    throw "Python 3 was not found. Install Python 3, then run this launcher again."
}

$apiProcess = Start-Process -FilePath $python.Source `
    -ArgumentList $pythonArguments `
    -WorkingDirectory $projectRoot `
    -PassThru

$apiReady = $false
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    if ($apiProcess.HasExited) {
        throw "The Python API stopped during startup. Check the API window for its error."
    }

    try {
        $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
        if ($health.backend -eq "flask" -and $health.database -eq "mysql") {
            $apiReady = $true
            break
        }
    } catch {
        Start-Sleep -Seconds 1
    }
}

if (-not $apiReady) {
    throw "The Flask API did not become ready. Check the Python window and XAMPP MySQL settings."
}

Open-Chrome
Write-Host "Smart Campus Flask + MySQL is running at $appUrl"
Write-Host "Keep the Python API window and XAMPP MySQL running while using the project."
