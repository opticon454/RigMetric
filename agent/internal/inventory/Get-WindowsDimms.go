package inventory

import (
	"context"
	"encoding/json"
	"strings"
)

func GetWindowsDIMMs(ctx context.Context, powershell string) []map[string]string {
	return ParseWindowsDIMMs(run(ctx, powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", `
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$modules = @(Get-CimInstance Win32_PhysicalMemory | Where-Object { $_.Capacity -gt 0 } | ForEach-Object {
    @{
        slot = [string]$_.DeviceLocator
        manufacturer = ([string]$_.Manufacturer).Trim()
        part_number = ([string]$_.PartNumber).Trim()
        size = [string]($_.Capacity / 1GB) + ' GB'
        configured_speed = if ($_.ConfiguredClockSpeed -gt 0) { [string]$_.ConfiguredClockSpeed + ' MT/s' } else { '' }
        rated_speed = if ($_.Speed -gt 0) { [string]$_.Speed + ' MT/s' } else { '' }
    }
})
ConvertTo-Json -InputObject $modules -Compress
`))
}

func ParseWindowsDIMMs(text string) []map[string]string {
	var modules []map[string]string
	if err := json.Unmarshal([]byte(strings.TrimPrefix(text, "\ufeff")), &modules); err != nil {
		return nil
	}
	var populated []map[string]string
	for _, module := range modules {
		if module["size"] != "" && module["size"] != "0 GB" {
			populated = append(populated, module)
		}
	}
	return populated
}
