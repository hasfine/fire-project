# 一键重置虚拟环境：清空数据卷 → 拉起容器 → seed 建档 → 建视图与只读账号 → 基线校验
# 用法（仓库根目录或 sim/ 下均可）：powershell -File sim/reset.ps1
# 回归测试前固定执行本脚本，保证每次基线一致（方案 §3A.1 原则三）

$ErrorActionPreference = "Stop"
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$SimDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $SimDir

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "[reset] .env 不存在，已从 .env.example 复制，请按需修改后重跑" -ForegroundColor Yellow
}
Get-Content ".env" | ForEach-Object {
    if ($_ -match '^\s*([^#=]+?)\s*=\s*(.*?)\s*$') {
        [Environment]::SetEnvironmentVariable($Matches[1].Trim(), $Matches[2], "Process")
    }
}

Write-Host "[reset] 1/5 停止并清空数据卷 ..."
docker compose down -v

Write-Host "[reset] 2/5 拉起虚拟环境（TB + MediaMTX + 推流 + 发生器）..."
docker compose up -d --build

Write-Host "[reset] 3/5 等待 ThingsBoard 就绪（清空数据卷后首次初始化约 5-8 分钟）..."
$deadline = (Get-Date).AddMinutes(12)
$attempt = 0
do {
    Start-Sleep -Seconds 5
    $ok = $false
    $attempt++
    try {
        $body = @{ username = $env:TB_USERNAME; password = $env:TB_PASSWORD } | ConvertTo-Json
        $resp = Invoke-RestMethod -Uri "$($env:TB_URL)/api/auth/login" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 5
        $ok = [bool]$resp.token
    } catch {
        if ($attempt % 6 -eq 1) { Write-Host "[reset] 等待中（第 $attempt 次尝试）：$($_.Exception.Message)" -ForegroundColor DarkGray }
        $ok = $false
    }
} until ($ok -or (Get-Date) -gt $deadline)
if (-not $ok) {
    Write-Host "[reset] Windows 侧访问 TB 失败，检查容器内部是否正常 ..." -ForegroundColor Yellow
    docker compose exec -T tb wget -q -O /dev/null http://localhost:9090/login
    if ($LASTEXITCODE -eq 0) {
        throw "TB 容器内部正常，但 Windows 无法访问 $($env:TB_URL) —— Docker 端口映射异常（若开着系统代理/VPN 请先关闭）。请执行 wsl --shutdown 后重启 Docker Desktop，再重跑本脚本"
    }
    throw "ThingsBoard 12 分钟内未就绪，请执行 docker compose logs tb 排查"
}

Write-Host "[reset] 4/5 设备建档 + 业务数据 + 只读视图 ..."
if (Test-Path ".runtime/tokens.json") { Remove-Item ".runtime/tokens.json" -Force }
conda run -n Agent python seed/seed_devices.py
Get-Content seed/seed_business.sql -Raw -Encoding UTF8 | docker compose exec -T tb psql -U thingsboard -d thingsboard -v ON_ERROR_STOP=1
Get-Content views.sql -Raw -Encoding UTF8 | docker compose exec -T tb psql -U thingsboard -d thingsboard `
    -v ON_ERROR_STOP=1 -v agent_ro_password="$($env:AGENT_RO_PASSWORD)"

Write-Host "[reset] 重启模拟器以加载新设备令牌 ..."
docker compose restart simulator | Out-Null

Write-Host "[reset] 5/5 基线校验（agent_ro 抽样查询 + 禁写验证）..."
$agentRoConn = "host=localhost dbname=thingsboard user=agent_ro password=$($env:AGENT_RO_PASSWORD)"
docker compose exec -T tb psql $agentRoConn -c "SELECT count(*) AS alarm_rows FROM v_agent_alarm;"
docker compose exec -T tb psql $agentRoConn -c "INSERT INTO sim_business.unit (unit_id, unit_name, address, owner_name, owner_phone, manager_name, manager_phone) VALUES ('X','X','X','X','X','X','X');"
if ($LASTEXITCODE -eq 0) { throw "禁写验证失败：agent_ro 竟然能写库，立即检查授权" }
Write-Host "[reset] 禁写验证通过（agent_ro 写库被拒绝）"

Write-Host "[reset] 完成。TB 控制台: $($env:TB_URL)  HLS 播放: http://localhost:8888/<stream>/index.m3u8" -ForegroundColor Green
