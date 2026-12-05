param(
    [string]$Folder,
    [datetime]$AnalysisDate = (Get-Date),
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$baseUrl = 'http://127.0.0.1:5188'
if ($Folder) {
    $paths = @(Get-ChildItem -LiteralPath $Folder -File | Where-Object { $_.Extension -in '.txt', '.md' } | Sort-Object Name | ForEach-Object FullName)
} else {
    Add-Type -AssemblyName System.Windows.Forms
    $picker = New-Object System.Windows.Forms.OpenFileDialog
    $picker.Title = 'Lumo - select TXT or Markdown files for one analysis'
    $picker.Filter = 'Text and Markdown files (*.txt;*.md)|*.txt;*.md'
    $picker.Multiselect = $true
    try {
        if ($picker.ShowDialog() -ne 'OK') { return }
        $paths = @($picker.FileNames)
    } finally {
        $picker.Dispose()
    }
}
if ($paths.Count -eq 0) { throw 'Select at least one TXT or Markdown file.' }

$files = @(foreach ($path in $paths) {
    @{
        name = [System.IO.Path]::GetFileName($path)
        content_base64 = [Convert]::ToBase64String([System.IO.File]::ReadAllBytes($path))
    }
})
$body = @{
    operation_id = [guid]::NewGuid().ToString()
    name = 'TXT - ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
    analysis_date = $AnalysisDate.ToString('yyyy-MM-dd')
    files = $files
} | ConvertTo-Json -Depth 4 -Compress
$run = Invoke-RestMethod -Method Post -Uri "$baseUrl/api/sets" -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
$resultUrl = "$baseUrl/?run=$($run.run_id)"
Write-Output $resultUrl
if (-not $NoBrowser) { Start-Process $resultUrl }
