# Перерисовывает картинки README через установленный Chrome.
$chrome = "$env:ProgramFiles\Google\Chrome\Application\chrome.exe"
$profile_dir = Join-Path $env:TEMP "aiofunpay-render"
$sizes = @{ banner = 577; demo = 664; events = 600 }
foreach ($name in $sizes.Keys) {
    $page = ([uri](Join-Path $PSScriptRoot "$name.html")).AbsoluteUri
    $image = Join-Path (Split-Path $PSScriptRoot) "$name.png"
    & $chrome --headless --no-first-run --user-data-dir=$profile_dir --hide-scrollbars `
        --force-device-scale-factor=2 --default-background-color=00000000 `
        --window-size="960,$($sizes[$name])" --screenshot=$image $page | Out-Null
}
