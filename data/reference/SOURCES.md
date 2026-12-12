# Reference BOM sources and licenses

PartPilot's component data comes from public open-hardware designs. Everything else in the data set
(plants, suppliers, prices, lead times, stock lots, purchase orders, substitute records and their approval status,
internal part numbers) is **synthetic** and produced by `data/generate.py`.

| File | Design | Source | License of the source | What was taken |
|---|---|---|---|---|
| `uno_r3.csv` | Arduino UNO Rev3 (UNO-TH_Rev3e) | Arduino's official CAD files for A000066, linked from <https://docs.arduino.cc/hardware/uno-rev3/> | Creative Commons Attribution-ShareAlike 4.0 (stated in the `License.txt` inside the CAD archive) | Part list read from the Eagle schematic: reference designators, values, packages and the part numbers given there. Where the schematic gives only a value and footprint (e.g. `100n` / `0603`), PartPilot picked a real catalogue part number; the `source` column says so. |
| `pico.csv` | Raspberry Pi Pico R3 | `RPI-PICO_PCB-R3_BOM-R3-PUBLIC.xlsx` in the Pico design files, linked from <https://www.raspberrypi.com/documentation/microcontrollers/pico-series.html> | "made available openly, with no limitations" (permission to use, copy, modify and distribute, per the `LICENSE.txt` in the archive) | All fitted BOM lines with manufacturer part numbers. Pico H header and debug-connector lines are from the product description; their part numbers were picked by PartPilot. |
| `mk3s_plus.csv` | Original Prusa i3 MK3S+ (kit) | Printed-part names from <https://github.com/prusa3d/Original-Prusa-i3> (branch MK3S) | GNU GPL v2.0 (repository `LICENSE`) | Printed-part file names (e.g. `x-end-idler.stl`). Mechanical hardware, motors, hotend, electronics modules and their quantities are an **approximation** of the public kit assembly manual, written by hand and simplified; this is not an official Prusa BOM. |

## Pinned upstream revisions and lineage

| File | Upstream revision used | Rows |
|---|---|---|
| `uno_r3.csv` | `A000066-cad-files.zip`, file `UNO-TH_Rev3e.sch` (Eagle 9.3.1, dated 2019-03-06), read 2026-11-23. The archive's hash was not recorded at the time. | 32 |
| `pico.csv` | Pico design archive `RP-008379-DS`, SHA-256 `90d120b7664bb1b7a458c50ab65ed087e28116e849f627793dc1ecf1585d415a` (contains `RPI-PICO_PCB-R3_BOM-R3-PUBLIC.xlsx`) | 27 |
| `mk3s_plus.csv` | `prusa3d/Original-Prusa-i3` branch `MK3S` at commit `529e5ad6892ce3b25015b7cca7f0481b8335a76c` (printed-part names only; 43 hardware rows are a hand-written approximation of the kit manual) | 72 |

`python data/generate.py` writes `data/raw/lineage.json` with the SHA-256 of each reference file, the license per
family, and the source family of every exported part and BOM parent (reference file, synthetic, or planted
data-quality row), plus `data/raw/NOTICE.md` with these terms, so the attribution travels with the exported tables.

The Einsy RAMBo mainboard is modelled as one bought module. Its design files are published by Ultimachine
(<https://github.com/ultimachine/Einsy-Rambo>) without a license file, so none of its BOM is copied here.

## License of the derived data

- `uno_r3.csv` is a derivative of a CC BY-SA 4.0 work and is shared under **CC BY-SA 4.0**
  (<https://creativecommons.org/licenses/by-sa/4.0/>). Attribution: Arduino UNO Rev3 reference design, Arduino.
- `pico.csv` follows the Raspberry Pi design-file terms quoted above.
- `mk3s_plus.csv` lists file names from a GPL-2.0 repository and hand-written approximations; it is shared under
  **GPL-2.0** to be safe.
- The generated tables in `data/raw/` inherit these terms for the rows that come from the files above.

"Arduino", "Raspberry Pi" and "Prusa" are trademarks of their owners. PartPilot is not affiliated with or endorsed by
any of them; the names are used only to identify the public designs the sample data is based on.
