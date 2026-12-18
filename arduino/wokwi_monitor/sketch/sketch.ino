/*
  wokwi_monitor.ino - virtual hardware node for the AI-Powered Smart Medical Emergency System,
  made for the Wokwi simulator (https://wokwi.com) with an ESP32 DevKit.

  WHAT IS SIMULATED
    Wokwi simulates the circuit: the ESP32, three slide bars (temperature, heart rate, SpO2) and switches.
    The numbers come from parts you set by hand, not from a body, so EVERY line says
    "source":"SIMULATED" / "mode":"SIMULATED". This is fixed in the code and cannot be switched to REAL.

  INPUT PARTS (see diagram.json)
    Slide bar "Temperature" -> GPIO34  25..45 C    (below 30 or above 43 = INVALID)
    Slide bar "Heart rate"  -> GPIO35  0..250 bpm  (below 30 or above 220 = INVALID)
    Slide bar "SpO2"        -> GPIO32    50..100 %   (below 70 = INVALID)
    Switch "Finger on"     -> GPIO27   off = heart rate and SpO2 sent as NOT_CONNECTED

  DEMO CONTROLS (change every case from the diagram, no typing needed)
    Switch "Temp probe connected" -> GPIO15  off = probe unplugged -> temperature NOT_CONNECTED (yellow)
    Switch "Network on"           -> GPIO5   off = network cut -> nothing sent (magenta LED)
    Button "Send now"             -> GPIO23  take and send a reading set immediately
    Button "Strict conditions"    -> GPIO2   toggles NORMAL <-> STRICT alert conditions
                                             NORMAL: 35-38 C, 50-120 bpm, SpO2 >= 92
                                             STRICT: 36-37.5 C, 60-100 bpm, SpO2 >= 95

  HOW TO SHOW EACH CASE
    all green           : default diagram (36.8 C, 75 bpm, 98 %, all switches on)
    temp INVALID        : slide the Temperature bar below 30 or above 43 C
    temp PROBE OFF      : turn "Temp probe connected" off (yellow)
    HR / SpO2 INVALID   : slide the bar fully left (HR < 30 / SpO2 < 70) or HR fully right (> 220)
    NO FINGER (yellow)  : turn "Finger on" off
    ALERT (blinking)    : fever (Temperature bar 39 C), HR 130, SpO2 88 - or press "Strict conditions"
    sent OK (cyan)     : press "Send now" with the token set and "Network on"
    not sent (magenta)   : turn "Network on" off, then press "Send now"

  STATUS LEDS (each through a 220 ohm resistor to GND)
    Temperature : GPIO25 green  = VALID         GPIO26 red    = INVALID (out of 30..43 C)   GPIO12 yellow = PROBE UNPLUGGED
    Heart rate  : GPIO33 green  = VALID         GPIO14 red    = INVALID      GPIO13 yellow = NO FINGER
    SpO2        : GPIO4  green  = VALID         GPIO16 red    = INVALID      GPIO17 yellow = NO FINGER
    Network     : GPIO18 blue   = Wi-Fi connected (blinks while connecting / waiting for NTP clock)
                  GPIO19 cyan   = last batch accepted by the server (all messages saved)
                  GPIO21 magenta = last batch NOT sent, network error, or server refused some readings
    Alert       : GPIO22 red    = BLINKS when a VALID reading is outside the normal clinical band:
                                  temp < 35.0 or > 38.0 C, HR < 50 or > 120 bpm, SpO2 < 92 %
                                  (local indication only - the backend makes the real decision)
    At boot all LEDs light for 1 s (lamp test).
    In serial mode (WIFI_DIRECT 0) the network LEDs stay off.

  OUTPUT - JSON Lines protocol (115200 baud), see arduino/emergency_monitor.
  LIVE DEMO (for a presentation)
    The LEDs follow the slide bars and switches LIVE (every 0.3 s); data is still sent every interval.
    Alert conditions can be changed while the simulation runs - type in the Serial Monitor:
      HELP                  list the commands
      LIMITS                show the current alert conditions
      TEMP <min> <max>      e.g. TEMP 36 37.5   -> alert when temperature is outside 36..37.5 C
      HR <min> <max>        e.g. HR 60 100
      SPO2 <min> <max>      e.g. SPO2 95 100
      RESET                 back to the default conditions
      NOW                   take and send a reading set immediately
      INTERVAL <ms>         change the send interval (e.g. INTERVAL 10000)
      STATUS                re-send the hello message
*/

#include <math.h>

// ------------------------------------------------------------------ configuration
#define WIFI_DIRECT 1                               // 0 = serial (option A), 1 = Wi-Fi post (option B)
const char DEVICE_ID[] = "WOKWI_ESP32_01";
const char FW_VERSION[] = "1.3.0";
const char MODE[] = "SIMULATED";                    // Wokwi is a simulator: never REAL
unsigned long sampleIntervalMs = 120000;            // one reading set every 2 minutes

#if WIFI_DIRECT
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <time.h>
const char BACKEND_URL[] = "https://ai-medical-emergency.onrender.com/api/iot/ingest/";
const char BRIDGE_TOKEN[] = "";                     // paste your token here, privately - never publish it
#endif

// ------------------------------------------------------------------ pins and conversions
const int PIN_TEMP = 34, PIN_HR = 35, PIN_SPO2 = 32, PIN_FINGER = 27;
const int PIN_PROBE = 15, PIN_NET = 5, PIN_BTN_NOW = 23, PIN_BTN_STRICT = 2;
bool strictMode = false, lastNowBtn = HIGH, lastStrictBtn = HIGH;

// LED pins
const int LED_T_OK = 25, LED_T_BAD = 26, LED_T_NC = 12;
const int LED_HR_OK = 33, LED_HR_BAD = 14, LED_HR_NC = 13;
const int LED_SP_OK = 4, LED_SP_BAD = 16, LED_SP_NC = 17;
const int LED_WIFI = 18, LED_SENT = 19, LED_FAIL = 21, LED_ALERT = 22;
const int ALL_LEDS[] = {LED_T_OK, LED_T_BAD, LED_T_NC, LED_HR_OK, LED_HR_BAD, LED_HR_NC,
                        LED_SP_OK, LED_SP_BAD, LED_SP_NC, LED_WIFI, LED_SENT, LED_FAIL, LED_ALERT};
// per sensor: {VALID, INVALID, NOT_CONNECTED}; -1 = this case cannot happen for that sensor
const int SENSOR_LEDS[3][3] = {
  {LED_T_OK, LED_T_BAD, LED_T_NC},
  {LED_HR_OK, LED_HR_BAD, LED_HR_NC},
  {LED_SP_OK, LED_SP_BAD, LED_SP_NC},
};

enum Status { VALID, INVALID, NOT_CONNECTED };
const char *const STATUS_NAMES[] = {"VALID", "INVALID", "NOT_CONNECTED"};

struct Sensor { const char *type; const char *unit; float lo, hi; float normLo, normHi; uint8_t decimals; };
const Sensor SENSORS[] = {        // lo/hi: plausible range (same as backend); normLo/normHi: DEFAULT alert band
  {"temperature", "C",   30, 43,  35.0, 38.0, 1},
  {"heart_rate",  "bpm", 30, 220, 50,   120,  0},
  {"spo2",        "%",   70, 100, 92,   100,  0},
};
// alert conditions in use - changed live with TEMP / HR / SPO2 commands
float alertLo[3], alertHi[3];
const char *const SENSOR_LABELS[] = {"Temperature", "Heart rate", "SpO2"};

char bootId[9];
unsigned long seq = 0, lastSample = 0, lastBlink = 0, lastLive = 0;
bool lastAbnormal[3] = {false, false, false};
bool helloSent = false, alertActive = false, blinkState = false;
String line, batch;
char cmdBuf[40];
uint8_t cmdLen = 0;

// ------------------------------------------------------------------ LEDs
void ledsInit() {
  for (int p : ALL_LEDS) { pinMode(p, OUTPUT); digitalWrite(p, HIGH); }   // lamp test
  delay(1000);
  for (int p : ALL_LEDS) digitalWrite(p, LOW);
}

// light exactly the LED that matches this sensor's status
void showSensorStatus(int i, Status st) {
  for (int k = 0; k < 3; k++) if (SENSOR_LEDS[i][k] >= 0) digitalWrite(SENSOR_LEDS[i][k], k == st ? HIGH : LOW);
}

void showPostResult(bool ok) {
  Serial.println(ok ? "LEDS  Network: CYAN = batch saved by the server" : "LEDS  Network: MAGENTA = batch NOT sent / refused");
  digitalWrite(LED_SENT, ok ? HIGH : LOW);
  digitalWrite(LED_FAIL, ok ? LOW : HIGH);
}

// called every loop: Wi-Fi LED and blinking alert LED
void updateLeds() {
  if (millis() - lastBlink >= 250) { lastBlink = millis(); blinkState = !blinkState; }
  digitalWrite(LED_ALERT, alertActive && blinkState ? HIGH : LOW);
#if WIFI_DIRECT
  bool wifi = WiFi.status() == WL_CONNECTED;
  bool clock = time(nullptr) > 1700000000;
  digitalWrite(LED_WIFI, wifi && clock ? HIGH : (blinkState ? HIGH : LOW));   // solid = ready, blink = not yet
#endif
}

// ------------------------------------------------------------------ sensors
float knob(int pin, float lo, float hi) { return lo + (hi - lo) * analogRead(pin) / 4095.0; }
float readTemperature() {
  if (digitalRead(PIN_PROBE) == HIGH) return NAN;   // "Temp probe connected" switch off
  return knob(PIN_TEMP, 25, 45);                     // slide bar "Temperature": 25..45 C
}
bool fingerOn() { return digitalRead(PIN_FINGER) == LOW; }

// ------------------------------------------------------------------ output
void emit(const String &json) {
  Serial.println(json);
#if WIFI_DIRECT
  if (json.indexOf("\"type\":\"reading\"") >= 0 || json.indexOf("\"type\":\"hello\"") >= 0) {
    time_t now = time(nullptr);
    if (now > 1700000000) {
      char iso[32];
      strftime(iso, sizeof(iso), "%Y-%m-%dT%H:%M:%SZ", gmtime(&now));
      String m = json.substring(0, json.length() - 1) + ",\"received_at\":\"" + iso + "\"}";
      if (batch.length() > 6000) {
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

void printLedState(const float v[3], const Status st[3]);
// read all inputs, decide each status, update the LEDs; returns values and statuses
void evaluate(float values[3], Status st[3]) {
  values[0] = readTemperature(); values[1] = knob(PIN_HR, 0, 250); values[2] = knob(PIN_SPO2, 50, 100);
  bool finger = fingerOn(), any = false;
  for (int i = 0; i < 3; i++) {
    const Sensor &s = SENSORS[i];
    st[i] = VALID;
    if (i == 0 && digitalRead(PIN_PROBE) == HIGH) st[i] = NOT_CONNECTED;   // probe unplugged: yellow
    else if (i > 0 && !finger) st[i] = NOT_CONNECTED;
    else if (isnan(values[i]) || values[i] < s.lo || values[i] > s.hi) st[i] = INVALID;
    bool ab = st[i] == VALID && (values[i] < alertLo[i] || values[i] > alertHi[i]);
    if (ab != lastAbnormal[i]) {                    // tell the audience what changed
      Serial.printf(">> %s %.1f %s : %s (condition %.1f..%.1f)\n", SENSOR_LABELS[i], values[i], s.unit,
                    ab ? "ALERT" : "back to normal", alertLo[i], alertHi[i]);
      lastAbnormal[i] = ab;
    }
    any |= ab;
    showSensorStatus(i, st[i]);
  }
  alertActive = any;
  printLedState(values, st);
}

// one readable line whenever the LEDs change - no "nan", only colours and reasons
const char *const COLOUR[] = {"GREEN", "RED", "YELLOW"};
String lastLedLine;
void printLedState(const float v[3], const Status st[3]) {
  String l = "LEDS  ";
  for (int i = 0; i < 3; i++) {
    l += String(SENSOR_LABELS[i]) + "=" + COLOUR[st[i]];
    if (st[i] == VALID) l += "(" + String(v[i], (unsigned)SENSORS[i].decimals) + SENSORS[i].unit + ")";
    else if (st[i] == NOT_CONNECTED) l += i == 0 ? "(probe unplugged)" : "(no finger)";
    else if (isnan(v[i])) l += "(no signal)";
    else l += "(" + String(v[i], (unsigned)SENSORS[i].decimals) + SENSORS[i].unit + " out of range)";
    l += "  ";
  }
  l += alertActive ? "ALERT=BLINKING" : "ALERT=off";
  if (l != lastLedLine) { Serial.println(l); lastLedLine = l; }
}

void liveCheck() {                                  // LEDs only, nothing is sent
  float v[3]; Status st[3];
  evaluate(v, st);
}

void sample() {
#if WIFI_DIRECT
  if (!helloSent && time(nullptr) > 1700000000) { sendHello(); helloSent = true; }
#endif
  float values[3]; Status st[3];
  evaluate(values, st);
  for (int i = 0; i < 3; i++) sendReading(SENSORS[i], st[i], values[i]);
  emit(header("heartbeat") + ",\"mode\":\"" + MODE + "\",\"uptime_ms\":" + millis() + "}");
}

#if WIFI_DIRECT
void postBatch() {
  const char *why = !strlen(BRIDGE_TOKEN) ? "BRIDGE_TOKEN is empty - paste your token"
                  : digitalRead(PIN_NET) == HIGH ? "network switched off (demo)"
                  : WiFi.status() != WL_CONNECTED ? "Wi-Fi not connected"
                  : time(nullptr) < 1700000000 ? "waiting for the internet clock (NTP)"
                  : !batch.length() ? "no readings to send" : nullptr;
  if (why) { Serial.printf("NOT SENT: %s\n", why); showPostResult(false); return; }
  WiFiClientSecure tls;
  tls.setInsecure();                                // demo only: Wokwi has no certificate store
  HTTPClient http;
  http.begin(tls, BACKEND_URL);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Bridge-Token", BRIDGE_TOKEN);
  int code = http.POST("{\"port\":\"wokwi-wifi\",\"messages\":[" + batch + "]}");
  Serial.printf("{\"type\":\"post\",\"http\":%d}\n", code);
  String reply = http.getString();
  bool refused = reply.indexOf("\"rejected\"") >= 0;
  if (refused) {
    Serial.print("SERVER REFUSED SOME READINGS: ");
    Serial.println(reply.substring(0, 600));
  }
  showPostResult(code >= 200 && code < 300 && !refused);
  if (code > 0 && code < 500) batch = "";
  http.end();
}
#endif

// ------------------------------------------------------------------ commands
void showLimits() {
  Serial.println("---- alert conditions (LED GPIO22 blinks outside these) ----");
  for (int i = 0; i < 3; i++)
    Serial.printf("  %-12s %6.1f .. %6.1f %s   (accepted sensor range %.0f..%.0f)\n", SENSOR_LABELS[i],
                  alertLo[i], alertHi[i], SENSORS[i].unit, SENSORS[i].lo, SENSORS[i].hi);
}

void resetLimits() {
  for (int i = 0; i < 3; i++) { alertLo[i] = SENSORS[i].normLo; alertHi[i] = SENSORS[i].normHi; }
}

// "TEMP 36 37.5" etc.
bool setLimit(int i, const char *args) {
  float lo, hi;
  if (sscanf(args, "%f %f", &lo, &hi) != 2 || lo >= hi || lo < SENSORS[i].lo || hi > SENSORS[i].hi) {
    Serial.printf("ERROR: use %s <min> <max>, min < max, inside %.0f..%.0f\n", SENSOR_LABELS[i], SENSORS[i].lo, SENSORS[i].hi);
    return false;
  }
  alertLo[i] = lo; alertHi[i] = hi;
  Serial.printf("OK: %s alert condition is now %.1f..%.1f %s\n", SENSOR_LABELS[i], lo, hi, SENSORS[i].unit);
  liveCheck();                                      // show the effect on the LEDs right away
  return true;
}

void applyMode() {
  if (strictMode) { alertLo[0] = 36; alertHi[0] = 37.5; alertLo[1] = 60; alertHi[1] = 100; alertLo[2] = 95; alertHi[2] = 100; }
  else resetLimits();
  Serial.printf("OK: %s conditions\n", strictMode ? "STRICT" : "NORMAL");
  showLimits();
  liveCheck();
}

// buttons pressed in the diagram (pressed = LOW)
void readButtons() {
  bool now = digitalRead(PIN_BTN_NOW), strict = digitalRead(PIN_BTN_STRICT);
  if (lastNowBtn == HIGH && now == LOW) {
    Serial.println(">> Send now pressed");
    sample();
#if WIFI_DIRECT
    postBatch();
#endif
  }
  if (lastStrictBtn == HIGH && strict == LOW) { strictMode = !strictMode; applyMode(); }
  lastNowBtn = now; lastStrictBtn = strict;
}

void handleCommand(char *cmd) {
  for (char *p = cmd; *p; p++) *p = toupper(*p);
  if (strncmp(cmd, "TEMP ", 5) == 0) setLimit(0, cmd + 5);
  else if (strncmp(cmd, "HR ", 3) == 0) setLimit(1, cmd + 3);
  else if (strncmp(cmd, "SPO2 ", 5) == 0) setLimit(2, cmd + 5);
  else if (strcmp(cmd, "LIMITS") == 0) showLimits();
  else if (strcmp(cmd, "RESET") == 0) { resetLimits(); Serial.println("OK: default conditions"); showLimits(); liveCheck(); }
  else if (strcmp(cmd, "NOW") == 0) {
    sample();
#if WIFI_DIRECT
    postBatch();
#endif
  }
  else if (strcmp(cmd, "HELP") == 0)
    Serial.println("Commands: LIMITS | TEMP <min> <max> | HR <min> <max> | SPO2 <min> <max> | RESET | NOW | INTERVAL <ms> | STATUS");
  else if (strncmp(cmd, "INTERVAL ", 9) == 0) {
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
  for (int p : {PIN_PROBE, PIN_NET, PIN_BTN_NOW, PIN_BTN_STRICT}) pinMode(p, INPUT_PULLUP);
  ledsInit();
  resetLimits();
  snprintf(bootId, sizeof(bootId), "%08lX", (unsigned long)esp_random());
#if WIFI_DIRECT
  WiFi.begin("Wokwi-GUEST", "", 6);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) { updateLeds(); delay(250); }
  configTime(0, 0, "pool.ntp.org", "time.google.com", "time.cloudflare.com");   // 3 servers: Wokwi's network is sometimes slow
  for (int i = 0; i < 80 && time(nullptr) < 1700000000; i++) { updateLeds(); delay(250); }
#endif
  sendHello();
#if WIFI_DIRECT
  helloSent = time(nullptr) > 1700000000;
#endif
  lastSample = millis() - sampleIntervalMs + 10000;   // first set 10 s after boot, then every interval
  showLimits();
  Serial.println("Type HELP for commands. LEDs follow the inputs live.");
}

void loop() {
  readCommands();
  readButtons();
  updateLeds();
  if (millis() - lastLive >= 300) { lastLive = millis(); liveCheck(); }
  if (millis() - lastSample >= sampleIntervalMs) {
    lastSample += sampleIntervalMs;
    sample();
#if WIFI_DIRECT
    postBatch();
    if (time(nullptr) < 1700000000) lastSample = millis() - sampleIntervalMs + 15000;  // no clock yet: try again in 15 s, not 2 min
#endif
  }
  delay(10);
}
