/*
  wokwi_monitor.ino - virtual hardware node for the AI-Powered Smart Medical Emergency System,
  made for the Wokwi simulator (https://wokwi.com) with an ESP32 DevKit.

  WHAT IS SIMULATED
    Wokwi simulates the circuit: the ESP32, an NTC temperature sensor, two knobs and a switch.
    The firmware reads them through the real ADC and GPIO code, exactly as it would on a desk.
    The numbers still come from parts you set by hand, not from a body, so EVERY line says
    "source":"SIMULATED" / "mode":"SIMULATED". This is fixed in the code and cannot be switched to REAL.

  PARTS (see diagram.json)
    NTC temperature sensor -> GPIO34   body temperature  (click the part in Wokwi to change it)
    Knob "Heart rate"      -> GPIO35   40..180 bpm
    Knob "SpO2"            -> GPIO32   80..100 %
    Switch "Finger on"     -> GPIO27   off = no finger on the sensor: heart rate and SpO2 are sent as
                                       NOT_CONNECTED with no value (nothing is ever invented)

  OUTPUT - same JSON Lines protocol as arduino/emergency_monitor (115200 baud):
    {"type":"hello","device_id":"WOKWI_ESP32_01","boot_id":"...","fw":"1.0.0","mode":"SIMULATED","interval_ms":5000,...}
    {"type":"reading","device_id":"WOKWI_ESP32_01","boot_id":"...","seq":1,"uptime_ms":5003,
     "sensor_type":"temperature","value":36.8,"unit":"C","source":"SIMULATED","status":"VALID"}
    {"type":"heartbeat",...}

  TWO WAYS TO REACH THE BACKEND (see README.md)
    A. Serial (default): Wokwi for VS Code serves the serial port on rfc2217://localhost:4000 and the
       existing bridge forwards it:  python manage.py run_arduino_bridge --port rfc2217://localhost:4000
    B. Wi-Fi (WIFI_DIRECT 1): the ESP32 joins the "Wokwi-GUEST" network and posts each batch to
       /api/iot/ingest/ itself. Fill BACKEND_URL and BRIDGE_TOKEN below in your PRIVATE copy only -
       never publish a Wokwi project or commit a file that contains the token.

  COMMANDS (Serial Monitor): INTERVAL <ms>  |  STATUS
*/

#include <math.h>

// ------------------------------------------------------------------ configuration
#define WIFI_DIRECT 1                               // 0 = serial (option A), 1 = Wi-Fi post (option B)
const char DEVICE_ID[] = "WOKWI_ESP32_01";          // register in Django admin as mode SIMULATED, approve it
const char FW_VERSION[] = "1.0.0";
const char MODE[] = "SIMULATED";                    // Wokwi is a simulator: never REAL
unsigned long sampleIntervalMs = 120000;          // one reading set every 2 minutes

#if WIFI_DIRECT
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <time.h>
const char BACKEND_URL[] = "https://ai-medical-emergency.onrender.com/api/iot/ingest/";
const char BRIDGE_TOKEN[] = "";                    // paste your token here, privately
#endif

// ------------------------------------------------------------------ pins and conversions
const int PIN_NTC = 34, PIN_HR = 35, PIN_SPO2 = 32, PIN_FINGER = 27;
const float NTC_BETA = 3950;                        // value of the Wokwi NTC part

enum Status { VALID, INVALID, NOT_CONNECTED };
const char *const STATUS_NAMES[] = {"VALID", "INVALID", "NOT_CONNECTED"};

struct Sensor { const char *type; const char *unit; float lo, hi; uint8_t decimals; };
const Sensor SENSORS[] = {                          // plausible ranges: same as the backend (iot_ingest.RULES)
  {"temperature", "C", 30, 43, 1},
  {"heart_rate", "bpm", 30, 220, 0},
  {"spo2", "%", 70, 100, 0},
};

char bootId[9];
unsigned long seq = 0, lastSample = 0;
bool helloSent = false;                             // hello reached the batch (needs the clock)
String line, batch;                                 // batch is used only in Wi-Fi mode
char cmdBuf[40];
uint8_t cmdLen = 0;

float readTemperature() {                           // formula from the Wokwi NTC part documentation
  int raw = analogRead(PIN_NTC);
  if (raw <= 0 || raw >= 4095) return NAN;          // open or shorted sensor
  return 1 / (log(1 / (4095.0 / raw - 1)) / NTC_BETA + 1.0 / 298.15) - 273.15;
}
float knob(int pin, float lo, float hi) { return lo + (hi - lo) * analogRead(pin) / 4095.0; }
bool fingerOn() { return digitalRead(PIN_FINGER) == LOW; }  // switch connects the pin to GND

// ------------------------------------------------------------------ output
void emit(const String &json) {
  Serial.println(json);
#if WIFI_DIRECT
  if (json.indexOf("\"type\":\"reading\"") >= 0 || json.indexOf("\"type\":\"hello\"") >= 0) {
    time_t now = time(nullptr);
    if (now > 1700000000) {                         // clock set by NTP; the backend needs a real timestamp
      char iso[32];
      strftime(iso, sizeof(iso), "%Y-%m-%dT%H:%M:%SZ", gmtime(&now));
      String m = json.substring(0, json.length() - 1) + ",\"received_at\":\"" + iso + "\"}";
      if (batch.length() > 6000) {                  // offline or no token: never fill the memory
        batch = "";
        Serial.println("{\"type\":\"error\",\"message\":\"unsent readings dropped (no connection or no token)\"}");
      }
      batch += (batch.length() ? "," : "") + m;
    }
  }
#endif
}

String header(const char *type) {
  return String("{\"type\":\"") + type + "\",\"device_id\":\"" + DEVICE_ID + "\",\"boot_id\":\"" + bootId + "\"";
}

void sendHello() {
  emit(header("hello") + ",\"fw\":\"" + FW_VERSION + "\",\"mode\":\"" + MODE + "\",\"interval_ms\":" +
       sampleIntervalMs + ",\"sensors\":[\"temperature\",\"heart_rate\",\"spo2\"],\"hardware\":\"wokwi-esp32\"}");
}

void sendReading(const Sensor &s, Status st, float v) {
  String j = header("reading") + ",\"seq\":" + (++seq) + ",\"uptime_ms\":" + millis() +
             ",\"sensor_type\":\"" + s.type + "\",\"value\":" + (st == VALID ? String(v, (unsigned)s.decimals) : String("null")) +
             ",\"unit\":\"" + s.unit + "\",\"source\":\"" + MODE + "\",\"status\":\"" + STATUS_NAMES[st] + "\"}";
  emit(j);
}

void sample() {
#if WIFI_DIRECT
  if (!helloSent && time(nullptr) > 1700000000) { sendHello(); helloSent = true; }  // server must learn the 2-min interval
#endif
  float values[3] = {readTemperature(), knob(PIN_HR, 40, 180), knob(PIN_SPO2, 80, 100)};
  bool finger = fingerOn();
  for (int i = 0; i < 3; i++) {
    const Sensor &s = SENSORS[i];
    Status st = VALID;
    if (i > 0 && !finger) st = NOT_CONNECTED;       // nothing to measure: no value is sent
    else if (isnan(values[i]) || values[i] < s.lo || values[i] > s.hi) st = INVALID;
    sendReading(s, st, values[i]);
  }
  emit(header("heartbeat") + ",\"mode\":\"" + MODE + "\",\"uptime_ms\":" + millis() + "}");
}

#if WIFI_DIRECT
void postBatch() {
  // say why nothing is sent, instead of staying silent
  const char *why = !strlen(BRIDGE_TOKEN) ? "BRIDGE_TOKEN is empty - paste your token"
                  : WiFi.status() != WL_CONNECTED ? "Wi-Fi not connected"
                  : time(nullptr) < 1700000000 ? "waiting for the internet clock (NTP)"
                  : !batch.length() ? "no readings to send" : nullptr;
  if (why) { Serial.printf("NOT SENT: %s\n", why); return; }
  WiFiClientSecure tls;
  tls.setInsecure();                                // demo only: Wokwi has no certificate store
  HTTPClient http;
  http.begin(tls, BACKEND_URL);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Bridge-Token", BRIDGE_TOKEN);
  int code = http.POST("{\"port\":\"wokwi-wifi\",\"messages\":[" + batch + "]}");
  Serial.printf("{\"type\":\"post\",\"http\":%d}\n", code);
  // HTTP 200 only means the batch arrived: each message has its own result ("saved" or "rejected" + reason)
  String reply = http.getString();
  if (reply.indexOf("\"rejected\"") >= 0) {          // show why, in plain text (not a JSON line)
    Serial.print("SERVER REFUSED SOME READINGS: ");
    Serial.println(reply.substring(0, 600));
  }
  if (code > 0 && code < 500) batch = "";           // keep the batch and retry after a network error
  http.end();
}
#endif

// ------------------------------------------------------------------ commands
void handleCommand(char *cmd) {
  for (char *p = cmd; *p; p++) *p = toupper(*p);
  if (strncmp(cmd, "INTERVAL ", 9) == 0) {
    long ms = atol(cmd + 9);
    if (ms >= 1000 && ms <= 600000) { sampleIntervalMs = ms; Serial.println("{\"type\":\"ack\",\"message\":\"interval changed\"}"); }
    else Serial.println("{\"type\":\"error\",\"message\":\"interval must be 1000..600000 ms\"}");
  } else if (strcmp(cmd, "STATUS") == 0) {
    sendHello();
  } else if (cmd[0]) {
    Serial.println("{\"type\":\"error\",\"message\":\"unknown command\"}");
  }
}

void readCommands() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') { cmdBuf[cmdLen] = '\0'; if (cmdLen) handleCommand(cmdBuf); cmdLen = 0; }
    else if (cmdLen < sizeof(cmdBuf) - 1) cmdBuf[cmdLen++] = c;
  }
}

// ------------------------------------------------------------------ main
void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  pinMode(PIN_FINGER, INPUT_PULLUP);
  snprintf(bootId, sizeof(bootId), "%08lX", (unsigned long)esp_random());
#if WIFI_DIRECT
  WiFi.begin("Wokwi-GUEST", "", 6);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(250);
  configTime(0, 0, "pool.ntp.org");
  for (int i = 0; i < 80 && time(nullptr) < 1700000000; i++) delay(250);   // wait up to 20 s for the clock
#endif
  sendHello();
#if WIFI_DIRECT
  helloSent = time(nullptr) > 1700000000;           // otherwise sample() sends it once the clock is set
#endif
  lastSample = millis() - sampleIntervalMs + 10000;   // first set 10 s after boot (Wi-Fi + clock ready), then every interval
}

void loop() {
  readCommands();
  if (millis() - lastSample >= sampleIntervalMs) {
    lastSample += sampleIntervalMs;
    sample();
#if WIFI_DIRECT
    postBatch();
#endif
  }
  delay(10);
}
