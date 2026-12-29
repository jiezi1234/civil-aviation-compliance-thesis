[CmdletBinding()]
param(
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._@-]*$')]
    [string]$Server = "82.157.170.254",
    [ValidateRange(1024,65535)]
    [int]$LocalPort = 18781,
    [switch]$InstallShortcut,
    [switch]$FromShortcut,
    [switch]$Stop,
    [switch]$NoOpen
)
$ErrorActionPreference = 'Stop'
$Endpoint = "http://127.0.0.1:$LocalPort"
trap {
    if (-not $FromShortcut) { throw }
    Add-Type -AssemblyName System.Windows.Forms
    [void][System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '民航合规问答')
    exit 1
}
if ($InstallShortcut) {
    $Desktop = [Environment]::GetFolderPath('DesktopDirectory')
    $LinkPath = Join-Path $Desktop '民航合规问答.lnk'
    $Target = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $Link = (New-Object -ComObject WScript.Shell).CreateShortcut($LinkPath)
    if ((Test-Path -LiteralPath $LinkPath) -and
        ($Link.TargetPath -ne $Target -or -not $Link.Arguments.Contains('"' + $PSCommandPath + '"'))) {
        throw "桌面已有其他同名快捷方式，未覆盖。"
    }
    $Link.TargetPath = $Target
    $Link.WorkingDirectory = Split-Path -Parent $PSScriptRoot
    $Link.Arguments = '-NoProfile -NoLogo -WindowStyle Hidden -File "{0}" -Server {1} -LocalPort {2} -FromShortcut' -f $PSCommandPath,$Server,$LocalPort
    $Link.Description = '检查问答服务，按需恢复 SSH 连接并打开对话页'
    $Link.IconLocation = "$env:SystemRoot\System32\shell32.dll,14"
    $Link.Save()
    Write-Output $LinkPath
    return
}
$Gateway = Join-Path $PSScriptRoot 'dialogue_gateway.py'
$Python = Join-Path (Split-Path -Parent $PSScriptRoot) '.venv\Scripts\pythonw.exe'
if ($Stop) {
    $Listener = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $LocalPort -State Listen -ErrorAction SilentlyContinue
    if (-not $Listener) { return }
    $Process = Get-CimInstance Win32_Process -Filter "ProcessId=$($Listener.OwningProcess)"
    $Expected = '-I -B "{0}" --port {1} --server {2} --ssh ' -f $Gateway,$LocalPort,$Server
    if ($Process.Name -ne 'pythonw.exe' -or -not $Process.CommandLine.Contains($Expected)) {
        throw "端口 $LocalPort 由其他进程占用，未执行停止操作。"
    }
    Stop-Process -Id $Process.ProcessId -ErrorAction Stop
    return
}
$Client = (Get-Command ssh.exe -CommandType Application -ErrorAction Stop).Source
$Common = @("-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=12")

function Test-CaacListener {
    $Network = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties()
    foreach ($Socket in $Network.GetActiveTcpListeners()) {
        if ($Socket.Port -eq $LocalPort -and $Socket.Address.ToString() -in @('127.0.0.1', '0.0.0.0')) {
            return $true
        }
    }
    return $false
}

function Test-CaacDialogue {
    if (-not (Test-CaacListener)) { return $false }
    try {
        $Health = Invoke-RestMethod -Uri "$Endpoint/health" -TimeoutSec 12 -UseBasicParsing -MaximumRedirection 0
        $KnownMode = ($Health.live_models -is [bool]) -and
            ((-not $Health.live_models) -or ($Health.chat_model -eq 'deepseek-flash'))
        return ($Health.dialogue_release -match '^[a-f0-9]{64}$' -and $KnownMode)
    } catch { return $false }
}

function Start-CaacGateway {
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf) -or -not (Test-Path -LiteralPath $Gateway -PathType Leaf)) {
        throw "请先在项目中恢复 .venv 虚拟环境及 scripts\dialogue_gateway.py。"
    }
    # Only this loopback listener survives the launcher. SSH is opened on request.
    $Options = '-I -B "{0}" --port {1} --server {2} --ssh "{3}"' -f $Gateway,$LocalPort,$Server,$Client
    try {
        $Startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ShowWindow=[uint16]0}
        $Launch = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
            CommandLine = ('"{0}" {1}' -f $Python,$Options)
            ProcessStartupInformation = $Startup
        }
    } catch {
        # Support Windows installations without a local CIM process provider.
        $Launch = $null
    }
    if ($null -ne $Launch -and $Launch.ReturnValue -eq 0) {
        return Get-Process -Id $Launch.ProcessId -ErrorAction SilentlyContinue
    }
    return Start-Process -FilePath $Python -ArgumentList $Options -WindowStyle Hidden -PassThru
}

if (-not (Test-CaacDialogue)) {
    & $Client @Common $Server 'cd /home/ubuntu/毕设 && bash scripts/server/dialogue.sh start'
    if ($LASTEXITCODE -ne 0) { throw "无法启动服务器上的问答服务，请核对项目 SSH 配置。" }
    if (-not (Test-CaacListener)) {
        $Listener = Start-CaacGateway
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Milliseconds 200
            if ((Test-CaacListener) -or -not $Listener -or $Listener.HasExited) { break }
        }
    }
    if (-not (Test-CaacDialogue)) {
        throw "无法连接问答服务，请检查网络或本机端口 $LocalPort 是否被占用。"
    }
}
Write-Output "$Endpoint/chat"
if (-not $NoOpen) { Start-Process "$Endpoint/chat" }
