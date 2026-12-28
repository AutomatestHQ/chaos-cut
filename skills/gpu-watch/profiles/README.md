# Device profiles

`gpuwatch detect` reads the machine (DMI product, NVIDIA GPU name and VRAM, hwmon sensors, tools) and picks the highest-priority profile whose `match` holds; `generic.json` (empty match, priority 0) catches everything else. The resolved result is saved to `~/.config/gpuwatch/device.json` by `gpuwatch detect --write` (the installer runs it).

| Field | Meaning |
| --- | --- |
| `match.dmi_product` / `match.gpu_name` / `match.hwmon` | case-insensitive substrings of `/sys/class/dmi/id/product_name` and the GPU name; hwmon names that must exist |
| `vram` | `{"from_house": "workstation.vram"}` (derived gate and guard), `{"reserve_frac_from_house": key}` (guard from the detected total), or explicit `{"gate_mib": N, "guard_mib": N}` |
| `thermal` | `{"from_house": key}` or explicit `pause_c`, `resume_c`, `abort_c`, `workers_when_shared` |
| `sensors.cpu` | list of `{"hwmon": name, "label": temp label}` tried in order; empty = auto (k10temp Tctl/Tdie, zenpower, coretemp Package id 0, cpu_thermal, acpitz) |
| `sensors.fans` | hwmon names whose `fan*_input` are reported; empty = every hwmon with fans |
| `sensors.nvme` | `{"hwmon": "nvme", "label": "Composite"}` entries for the NVMe temperature; empty = auto |
| `sensors.fan_map` | fan name -> the sensors it cools (`cpu`, `gpu`, `nvme`), so the fan-failure rule ignores a fan that idles at 0 RPM by design; absent = the literal rule (any fan at 0 RPM while any temperature is above `workstation.watch.protect.abort.fan_zero_temp_c`) |
| `sensors.require` | sensors that must be readable (`cpu_util`, `ram`, `cpu_temp`, `gpu_util`, `gpu_temp`, `nvme_temp`, `fans`); absent = what detection found on this machine; an unreadable required sensor holds new jobs |
| `protect` | optional overrides of single `workstation.watch.protect` keys for this device |
| `fan_control` | `kind`: `fans-during-jobs` (root preset helper through `sudo -n`), `none`, or `auto` with `prefer`; an unusable kind resolves to `none` with the reason |
| `power_control` | `kind`: `powerprofilesctl`, `asusctl`, `none`, or `auto` with `prefer` |
| `governor` | false = never touch fans or profiles on this device |

New device: copy `generic.json`, set `id`, `match`, limits and controllers, raise `priority`, run `gpuwatch detect` and check the printed `profile`. Measure the real VRAM peak and temperatures before trusting the numbers.
