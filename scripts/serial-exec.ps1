# 通过 USB 虚拟串口 (COM6) 向手机发送命令并读取输出
param(
    [Parameter(Mandatory=$true)]
    [string]$Cmd,
    [string]$PortName = "COM6",
    [int]$WaitMs = 2500
)

$port = New-Object System.IO.Ports.SerialPort $PortName, 115200, None, 8, One
$port.DtrEnable = $true
$port.RtsEnable = $true
$port.ReadTimeout = 500
$port.Open()
try {
    Start-Sleep -Milliseconds 200
    $null = $port.ReadExisting()
    # 发送 Ctrl+C 与回车清空缓冲并唤醒提示符
    $port.Write([char]3 + "`r")
    Start-Sleep -Milliseconds 300
    $null = $port.ReadExisting()

    $port.Write("$Cmd; echo __SERIAL_""DONE""__`r")
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $buf = ""
    while ($sw.ElapsedMilliseconds -lt $WaitMs) {
        try {
            $chunk = $port.ReadExisting()
            if ($chunk) { $buf += $chunk }
            if ($buf -match "__SERIAL_DONE__") { break }
        } catch {}
        Start-Sleep -Milliseconds 100
    }
    Write-Output $buf
} finally {
    $port.Close()
}
