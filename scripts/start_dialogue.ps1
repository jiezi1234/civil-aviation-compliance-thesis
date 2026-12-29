[CmdletBinding()]
param(
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._@-]*$')]
    [string]$Server = "82.157.170.254",
    [switch]$NoOpen
)
$ErrorActionPreference = 'Stop'
$Endpoint = "http://127.0.0.1:18781"
$Client = (Get-Command ssh.exe -CommandType Application -ErrorAction Stop).Source
$Common = @("-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=12")

function Test-CaacDialogue {
    try {
        $Health = Invoke-RestMethod -Uri "$Endpoint/health" -TimeoutSec 3 -UseBasicParsing
        $KnownMode = ($Health.live_models -is [bool]) -and
            ((-not $Health.live_models) -or ($Health.chat_model -eq 'deepseek-flash'))
        return ($Health.dialogue_release -match '^[a-f0-9]{64}$' -and $KnownMode)
    } catch { return $false }
}

if (-not (Test-CaacDialogue)) {
    & $Client @Common $Server 'cd /home/ubuntu/毕设 && bash scripts/server/dialogue.sh start'
    if ($LASTEXITCODE -ne 0) { throw "无法启动服务器上的问答服务，请核对项目 SSH 配置。" }
    if (-not (Test-CaacDialogue)) {
        $Arguments = $Common + @("-N", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=25",
            "-o", "ServerAliveCountMax=3", "-L", "127.0.0.1:18781:127.0.0.1:18781", $Server)
        $Forward = Start-Process -FilePath $Client -ArgumentList $Arguments -WindowStyle Hidden -PassThru
        for ($i = 0; $i -lt 12; $i++) {
            Start-Sleep -Milliseconds 400
            if (Test-CaacDialogue) { break }
            if ($Forward.HasExited) { break }
        }
        if (-not (Test-CaacDialogue)) {
            if (-not $Forward.HasExited) { $Forward.Kill() }
            throw "无法连接问答服务，请检查端口 18781 是否被占用。"
        }
        Write-Output "本次 SSH 转发进程号 $($Forward.Id)"
    }
}
Write-Output "$Endpoint/chat"
if (-not $NoOpen) { Start-Process "$Endpoint/chat" }
