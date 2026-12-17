# Wokwi ESP32 monitor (virtual hardware)

A simulated circuit for the IoT path: ESP32 DevKit, NTC temperature sensor, two knobs (heart rate, SpO2)
and a "Finger on" switch, running in the [Wokwi](https://wokwi.com) simulator.

**Everything this board sends is SIMULATED.** Wokwi simulates the electronics, but the values come from parts
you set by hand, not from a body. The sketch can only send `"SIMULATED"`, and the backend refuses its data
if the device is registered as REAL.

```
Wokwi ESP32 (sketch.ino)
   | A. serial  -> rfc2217://localhost:4000 -> python manage.py run_arduino_bridge   (default)
   | B. Wi-Fi   -> HTTPS POST /api/iot/ingest/ directly                              (WIFI_DIRECT 1)
   v
patient_monitoring/iot_ingest.py -> IoT devices panel on the operator dashboard (labelled SIMULATED)
```

| File | Purpose |
|---|---|
| `sketch.ino` | Firmware: reads the parts, prints JSON Lines (same protocol as `../emergency_monitor`) |
| `diagram.json` | The circuit |
| `wokwi.toml` | Wokwi for VS Code settings (firmware path, serial port 4000 for the bridge) |

## Parts

| Part | Pin | Sends |
|---|---|---|
| NTC temperature sensor | GPIO34 | body temperature (click the part during the simulation to change it) |
| Knob "Heart rate" | GPIO35 | 40-180 bpm (starts at 76) |
| Knob "SpO2" | GPIO32 | 80-100 % (starts at 98) |
| Switch "Finger on" | GPIO27 | off = heart rate and SpO2 are sent as `NOT_CONNECTED` with no value |

A temperature outside 30-43 °C is sent as `INVALID` with no value, the same as a real sensor fault.

## 1. Register the device (once)

Django admin -> **IoT devices** -> add `WOKWI_ESP32_01`, mode **Simulation**, tick **approved**, choose the
patient whose dashboard should show it. (If you skip this, the first message registers it as pending and
nothing is stored until you approve it.)

## 2a. Quick look in the browser (no backend)

Open <https://wokwi.com/projects/new/esp32>, paste `sketch.ino` and `diagram.json` into the two tabs and press
Start. The serial monitor shows the JSON lines. Turn the knobs or flip the switch and watch the values change.
Keep the project private (do not press Share) if you ever put a token in it.

## 2b. Option A - send to the backend through the serial bridge (recommended)

Needs VS Code with the **Wokwi Simulator** extension (check Wokwi's current licence terms) and
`arduino-cli` with the ESP32 core:

```powershell
arduino-cli core install esp32:esp32
cd F:\kaggle\AI_Medical_Emergency_System\arduino\wokwi_monitor
arduino-cli compile --fqbn esp32:esp32:esp32 --output-dir build sketch.ino
```

The compiled files must be named as `wokwi.toml` expects (`build/sketch.ino.bin`, `build/sketch.ino.elf`).
In VS Code: **Wokwi: Start Simulator**. Then, in another window:

```powershell
cd F:\kaggle\AI_Medical_Emergency_System\backend
.\venv\Scripts\python.exe manage.py run_arduino_bridge --port rfc2217://localhost:4000
```

The bridge adds the timestamp and posts to Django exactly as for a real Arduino. No token goes into the sketch.

## 2c. Option B - Wi-Fi straight to the server

In a **private copy** of `sketch.ino`: set `WIFI_DIRECT 1`, set `BACKEND_URL` and paste the bridge token
into `BRIDGE_TOKEN`. The board joins the free `Wokwi-GUEST` network, gets the time from NTP and posts every
2 minutes. Never commit that copy or share the Wokwi project: anyone with the token can send readings.
The TLS certificate is not checked (`setInsecure`), which is acceptable for a demonstration only.

## Checked

* 2026-12-16 in wokwi.com: compiles and runs in both modes. Serial mode printed hello, then
  temperature 36.8 °C, heart rate 76 bpm, SpO2 98 % every 2 minutes; with the finger switch off,
  heart rate and SpO2 were `NOT_CONNECTED` with `null`. Wi-Fi mode connected to Wokwi-GUEST,
  set the clock by NTP and stamped each message (no post was made: token left empty).
* `backend/patient_monitoring/test_wokwi.py`: the captured lines pass through the real parser and ingest
  code and are stored as SIMULATED; a REAL-registered device refuses them.
* 2026-12-16: Wi-Fi mode (option B) posted to the live Render server, HTTP 200 for every batch.
* Not yet run: option A through the serial bridge.
