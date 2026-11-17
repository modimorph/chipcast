# Abort (exit 1) when the phone-hotspot adapter "Wi-Fi" is Up or carries the default route. Home links (Ethernet, Wi-Fi 6) pass.
$a = Get-NetAdapter -Name 'Wi-Fi' -ErrorAction SilentlyContinue
if ($a -and $a.Status -eq 'Up') { Write-Output 'HOTSPOT UP: abort'; exit 1 }
$r = Get-NetRoute -DestinationPrefix 0.0.0.0/0 | Sort-Object { $_.RouteMetric + (Get-NetIPInterface -InterfaceIndex $_.ifIndex -AddressFamily IPv4).InterfaceMetric } | Select-Object -First 1
$n = (Get-NetAdapter -InterfaceIndex $r.ifIndex).Name
if ($n -eq 'Wi-Fi') { Write-Output 'DEFAULT ROUTE IS HOTSPOT: abort'; exit 1 }
Write-Output "OK default route: $n"
