# Pick, for each npm package, the newest stable version published on/before a cutoff date (supply-chain safety).
param([string]$Cutoff = "2026-10-30")
$pkgs = "react","react-dom","vite","tailwindcss","@tailwindcss/vite","lightweight-charts","recharts",
        "@tanstack/react-query","react-router","lucide-react","@vitejs/plugin-react","typescript",
        "@types/react","@types/react-dom","@fontsource-variable/inter","@fontsource-variable/jetbrains-mono","clsx"
$c = [datetime]::Parse($Cutoff)
foreach ($p in $pkgs) {
  $t = npm view $p time --json 2>$null | ConvertFrom-Json
  $best = $t.PSObject.Properties | Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' -and [datetime]$_.Value -le $c } |
    Sort-Object { [datetime]$_.Value } | Select-Object -Last 1
  "{0}@{1}" -f $p, $best.Name
}
