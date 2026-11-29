/*
  Portal Gauge (twin) - PC load gauge, two rings side by side
  Black Portal 3D

  Hardware
    - Waveshare ESP32-C6-Zero or ESP32-C3-Zero
    - 2 x 8 WS2812 LED ring (32 mm)
    Wiring: ESP 5V -> both rings 5V, GND -> both GND,
            GPIO PIN_LEDS -> LEFT ring DIN, left ring DOUT -> RIGHT ring DIN.
    Powered from the computer's USB-C port.

  Each ring is a bar gauge that starts at the zero mark (6 o'clock) and fills clockwise,
  green -> yellow -> red. Above 95 % it pulses.

    Each ring can show CPU, RAM or GPU - chosen from the companion app (default: left CPU,
    right GPU). A ring set to GPU shows RAM instead if the computer can't report GPU load.
    No data for a few seconds -> slow white idle animation.

  Button (BOOT, GPIO9 - only reachable with the enclosure open)
    short press -> next preset (CPU|GPU, CPU|RAM, RAM|GPU), hold -> next brightness level

  Serial protocol (USB, newline-terminated ASCII)
    Host -> light:  ?   identify -> "PORTAL-GAUGE <version> <chip>" + STATE line
                    C<n> R<n> G<n>   stats 0-100 (G-1 = no GPU)
                    P<l><r> ring sources, 0=CPU 1=RAM 2=GPU (e.g. P02 = left CPU, right GPU)
                    M<0-2> preset   B<0-3> brightness   X idle now
                    T<0-1> colours: 0 = load gradient, 1 = single colour   K<rrggbb> single colour (hex)
                    I<0-2> idle: comet / breathing / off    S<0-2> speed: fast / normal / smooth
                    A<0-1> pulse above 95 %   D<0-1> show unlit ring   H<0-1> peak marker
                    N<0-1> night dimming (not saved; the app sends it on a schedule)
    Light -> host:  STATE P<l><r> B<b> T<t> K<rrggbb> I<i> S<s> A<a> D<d> H<h> N<n>
                    (after identify and whenever a setting changes)

  Arduino IDE: board "ESP32C6 Dev Module" or "ESP32C3 Dev Module", Tools > USB CDC On Boot: Enabled.
  Tested with: esp32 core 3.3.10 and Adafruit NeoPixel 1.15.6. Other core versions are NOT
  guaranteed: core 3.3.12 builds ran but did not answer over USB.
*/

#include <Adafruit_NeoPixel.h>
#include <Preferences.h>

// The companion app talks over the chip's built-in USB port. That port is "Serial" when
// Tools > USB CDC On Boot is Enabled, and "USBSerial" when it is Disabled - work either way.
#if ARDUINO_USB_CDC_ON_BOOT
#define PC Serial
#else
#define PC USBSerial
#endif

// ------------------------------------------------------------------
// Hardware configuration - adjust after assembly
// ------------------------------------------------------------------
#define FW_ID      "PORTAL-GAUGE"
#define FW_VERSION "2.3.1"

constexpr uint8_t PIN_LEDS        = 2;   // data out to LEFT ring DIN
constexpr uint8_t PIN_BUTTON      = 9;   // on-board BOOT button (active low)
#if CONFIG_IDF_TARGET_ESP32C3
constexpr uint8_t PIN_ONBOARD_RGB = 10;  // on-board WS2812 of the ESP32-C3-Zero, switched off at boot
#else
constexpr uint8_t PIN_ONBOARD_RGB = 8;   // on-board WS2812 of the ESP32-C6-Zero, switched off at boot
#endif

constexpr uint8_t RING_COUNT = 8;
constexpr uint8_t NUM_RINGS  = 2;
constexpr uint8_t NUM_LEDS   = RING_COUNT * NUM_RINGS;

// Which LED sits just clockwise of the zero mark, and whether the ring's numbering runs
// anticlockwise (when seen from the front). Set these once the rings are mounted:
// the bar should start next to the gap at the bottom and fill clockwise.
const uint8_t RING_START[NUM_RINGS]    = {1, 1};      // {left, right}
const bool    RING_REVERSED[NUM_RINGS] = {false, false};

// 4 brightness levels; 255 = full WS2812 brightness. 140 keeps 16 LEDs ~0.55 A worst case (all white).
const uint8_t BRIGHTNESS_LEVELS[4] = {20, 45, 85, 140};

constexpr uint32_t DATA_TIMEOUT_MS = 5000;  // no stats for this long -> idle animation
constexpr uint32_t FRAME_MS        = 16;    // ~60 fps
constexpr uint32_t HOLD_MS         = 700;
constexpr uint32_t DEBOUNCE_MS     = 30;
constexpr uint32_t OVERLAY_MS      = 900;
const float        EASING_LEVELS[3] = {14.0f, 6.0f, 2.5f};  // fast / normal / smooth
constexpr uint8_t  TRACK_LEVEL     = 3;     // faint glow of unlit LEDs when "show unlit ring" is on
constexpr float    ALERT_THRESHOLD = 95.0f;
constexpr uint32_t PEAK_HOLD_MS    = 2500;  // peak marker stays this long, then falls
constexpr float    PEAK_FALL       = 25.0f; // percent per second

// ------------------------------------------------------------------

Adafruit_NeoPixel strip(NUM_LEDS, PIN_LEDS, NEO_GRB + NEO_KHZ800);
Preferences prefs;

enum Stat : uint8_t { CPU = 0, RAM = 1, GPU = 2 };
enum Overlay : uint8_t { OV_NONE = 0, OV_SOURCE, OV_BRIGHTNESS };
constexpr uint8_t PRESET_COUNT = 3;
const uint8_t PRESETS[PRESET_COUNT][NUM_RINGS] = {{CPU, GPU}, {CPU, RAM}, {RAM, GPU}};

float    target[3] = {0, 0, 0};
float    shown[3]  = {0, 0, 0};
bool     gpuValid  = false;
uint32_t lastDataMs = 0;
bool     everHadData = false;

uint8_t source[NUM_RINGS] = {CPU, GPU};   // what each ring shows {left, right}
uint8_t briLevel = 2;
uint8_t theme    = 0;             // 0 = load gradient, 1 = single colour
uint32_t accent  = 0xFFFFFF;      // the single colour
uint8_t idleStyle = 0;            // 0 comet, 1 breathing, 2 off
uint8_t speed    = 1;             // index into EASING_LEVELS
bool    alertOn  = true;
bool    dimRing  = true;          // faint glow on unlit LEDs
bool    peakOn   = false;
bool    nightDim = false;
float    peakVal[NUM_RINGS] = {0, 0};
uint32_t peakAt[NUM_RINGS]  = {0, 0};

Overlay  overlay = OV_NONE;
uint32_t overlayUntil = 0;

char    lineBuf[96];
uint8_t lineLen = 0;

// ---------------- colour helpers ----------------

static inline uint8_t clamp8(float v) {
  if (v <= 0) return 0;
  if (v >= 255) return 255;
  return (uint8_t)(v + 0.5f);
}

static uint32_t scaleColor(uint32_t c, float k) {
  if (k <= 0) return 0;
  if (k > 1) k = 1;
  return strip.Color(clamp8((uint8_t)(c >> 16) * k), clamp8((uint8_t)(c >> 8) * k), clamp8((uint8_t)c * k));
}

static uint32_t valueColor(float v) {           // 0-100: green -> yellow -> red
  if (theme == 1) return accent;
  if (v < 0) v = 0;
  if (v > 100) v = 100;
  return strip.ColorHSV((uint16_t)(21845.0f * (1.0f - v / 100.0f)), 255, 255);
}

static float pulse(uint32_t now, float periodMs) {
  return 0.5f + 0.5f * sinf((float)now * 6.2831853f / periodMs);
}

// Position i (0 = first after the zero mark, clockwise) on ring r -> strip index.
static uint8_t ledIndex(uint8_t r, uint8_t i) {
  uint8_t pos = RING_REVERSED[r] ? (RING_COUNT - i) % RING_COUNT : i;
  return r * RING_COUNT + (RING_START[r] + pos) % RING_COUNT;
}

static void setPx(uint8_t idx, uint32_t c) { strip.setPixelColor(idx, strip.gamma32(c)); }
static void setTrack(uint8_t idx) {
  uint8_t t = dimRing ? TRACK_LEVEL : 0;
  strip.setPixelColor(idx, strip.Color(t, t, t));
}

// ---------------- drawing ----------------

static void drawBar(uint8_t r, float value, uint32_t now) {
  float lit = value / 100.0f * RING_COUNT;
  float alert = (alertOn && value >= ALERT_THRESHOLD) ? (0.55f + 0.45f * pulse(now, 700)) : 1.0f;
  for (uint8_t i = 0; i < RING_COUNT; i++) {
    float f = lit - i;
    if (f < 0) f = 0;
    if (f > 1) f = 1;
    if (f < 0.05f) { setTrack(ledIndex(r, i)); continue; }
    float posValue = (i + 0.5f) * 100.0f / RING_COUNT;
    setPx(ledIndex(r, i), scaleColor(valueColor(posValue), f * alert));
  }
  if (!peakOn) return;
  // peak marker: remember the highest recent value, hold it, then let it fall
  if (value >= peakVal[r]) { peakVal[r] = value; peakAt[r] = now; }
  else if (now - peakAt[r] > PEAK_HOLD_MS) {
    peakVal[r] -= PEAK_FALL * FRAME_MS / 1000.0f;
    if (peakVal[r] < value) peakVal[r] = value;
  }
  int8_t p = (int8_t)ceilf(peakVal[r] / 100.0f * RING_COUNT - 0.5f) - 1;   // LED holding the peak
  if (p >= 0 && p < RING_COUNT && p >= (int8_t)ceilf(lit - 0.05f))         // only beyond the lit bar
    setPx(ledIndex(r, p), theme == 1 ? scaleColor(accent, 0.45f) : strip.Color(255, 255, 255));
}

// "No reading" (e.g. GPU on a computer that can't report it): slow dim pulse.
static void drawUnavailable(uint8_t r, uint32_t now) {
  float k = 0.04f + 0.08f * pulse(now, 2500);
  for (uint8_t i = 0; i < RING_COUNT; i++) setPx(ledIndex(r, i), scaleColor(strip.Color(255, 255, 255), k));
}

static void drawStat(uint8_t r, Stat s, uint32_t now) {
  if (s == GPU && !gpuValid) drawUnavailable(r, now);
  else drawBar(r, shown[s], now);
}

static void drawGauge(uint32_t now) {
  for (uint8_t r = 0; r < NUM_RINGS; r++) {
    Stat s = (Stat)source[r];
    if (s == GPU && !gpuValid) s = RAM;          // no GPU reading -> show RAM instead
    drawStat(r, s, now);
  }
}

// Idle: white comets circling both rings in step / slow breathing / dark.
static void drawIdle(uint32_t now) {
  uint32_t base = (theme == 1) ? accent : strip.Color(255, 255, 255);
  if (idleStyle == 2) { strip.clear(); return; }
  if (idleStyle == 1) {
    float k = 0.03f + 0.22f * pulse(now, 5000);
    for (uint8_t i = 0; i < NUM_LEDS; i++) setPx(i, scaleColor(base, k));
    return;
  }
  float head = fmodf((float)now / 3000.0f, 1.0f) * RING_COUNT;
  for (uint8_t r = 0; r < NUM_RINGS; r++) {
    for (uint8_t i = 0; i < RING_COUNT; i++) {
      float d = head - i;
      if (d < 0) d += RING_COUNT;
      float k = d < 4.0f ? (1.0f - d / 4.0f) : 0.0f;
      k = k * k * (0.35f + 0.25f * pulse(now, 6000));
      if (k < 0.02f) setTrack(ledIndex(r, i));
      else setPx(ledIndex(r, i), scaleColor(base, k));
    }
  }
}

// Feedback after a change. Source: each ring lights 1/2/3 LEDs for CPU/RAM/GPU.
// Brightness: 2/4/6/8 LEDs on both rings.
static void drawOverlay() {
  strip.clear();
  for (uint8_t r = 0; r < NUM_RINGS; r++) {
    uint8_t n = (overlay == OV_SOURCE) ? source[r] + 1 : (briLevel + 1) * 2;
    for (uint8_t i = 0; i < n && i < RING_COUNT; i++) setPx(ledIndex(r, i), strip.Color(255, 255, 255));
  }
}

// ---------------- settings ----------------

static void sendState() {
  PC.printf("STATE P%u%u B%u T%u K%06lX I%u S%u A%u D%u H%u N%u\n", source[0], source[1], briLevel, theme,
            (unsigned long)accent, idleStyle, speed, alertOn, dimRing, peakOn, nightDim);
}
static void applyBrightness() {
  uint8_t b = BRIGHTNESS_LEVELS[briLevel];
  if (nightDim) b = BRIGHTNESS_LEVELS[0] / 2;      // night: dimmer than the lowest level
  strip.setBrightness(b);
}

static void saveSettings() {
  prefs.putUChar("lsrc", source[0]);
  prefs.putUChar("rsrc", source[1]);
  prefs.putUChar("bri", briLevel);
  prefs.putUChar("theme", theme);
  prefs.putUInt("accent", accent);
  prefs.putUChar("idle", idleStyle);
  prefs.putUChar("speed", speed);
  prefs.putUChar("alert", alertOn);
  prefs.putUChar("dim", dimRing);
  prefs.putUChar("peak", peakOn);
}

// Generic setter for the simple options: saves, reports, no LED feedback.
static void changed() { saveSettings(); sendState(); }

static void setSources(uint8_t left, uint8_t right, bool feedback) {
  source[0] = left % 3;
  source[1] = right % 3;
  saveSettings();
  sendState();
  if (feedback) { overlay = OV_SOURCE; overlayUntil = millis() + OVERLAY_MS; }
}

static void nextPreset() {
  uint8_t next = 0;                                 // preset after the current pair (or the first)
  for (uint8_t i = 0; i < PRESET_COUNT; i++)
    if (PRESETS[i][0] == source[0] && PRESETS[i][1] == source[1]) next = (i + 1) % PRESET_COUNT;
  setSources(PRESETS[next][0], PRESETS[next][1], true);
}

static void setBrightness(uint8_t b, bool feedback) {
  briLevel = b % 4;
  applyBrightness();
  saveSettings();
  sendState();
  if (feedback) { overlay = OV_BRIGHTNESS; overlayUntil = millis() + OVERLAY_MS; }
}

static void setTheme(uint8_t t) {
  theme = t ? 1 : 0;
  saveSettings();
  sendState();
}

// ---------------- serial ----------------

static float clampPct(long v) { return v < 0 ? 0 : (v > 100 ? 100 : (float)v); }

static void handleLine(char *line) {
  bool gotStats = false;
  char *tok = strtok(line, " \t\r");
  while (tok) {
    char key = tok[0];
    long val = (tok[1] != '\0') ? strtol(tok + 1, nullptr, 10) : 0;
    switch (key) {
      case '?': PC.printf("%s %s %s\n", FW_ID, FW_VERSION, CONFIG_IDF_TARGET); sendState(); break;
      case 'C': target[CPU] = clampPct(val); gotStats = true; break;
      case 'R': target[RAM] = clampPct(val); gotStats = true; break;
      case 'G':
        gpuValid = (val >= 0);
        target[GPU] = gpuValid ? clampPct(val) : 0;
        gotStats = true;
        break;
      case 'P':                                     // P<l><r>, e.g. P02
        if (tok[1] >= '0' && tok[1] <= '2' && tok[2] >= '0' && tok[2] <= '2')
          setSources(tok[1] - '0', tok[2] - '0', true);
        break;
      case 'M': if (val >= 0 && val < PRESET_COUNT) setSources(PRESETS[val][0], PRESETS[val][1], true); break;
      case 'B': if (val >= 0 && val < 4) setBrightness(val, true); break;
      case 'T': setTheme(val); break;
      case 'K': accent = strtoul(tok + 1, nullptr, 16) & 0xFFFFFF; if (!accent) accent = 0xFFFFFF; changed(); break;
      case 'I': if (val >= 0 && val <= 2) { idleStyle = val; changed(); } break;
      case 'S': if (val >= 0 && val <= 2) { speed = val; changed(); } break;
      case 'A': alertOn = val != 0; changed(); break;
      case 'D': dimRing = val != 0; changed(); break;
      case 'H': peakOn = val != 0; peakVal[0] = peakVal[1] = 0; changed(); break;
      case 'N': nightDim = val != 0; applyBrightness(); sendState(); break;
      case 'X': lastDataMs = 0; everHadData = false; break;
      default: break;
    }
    tok = strtok(nullptr, " \t\r");
  }
  if (gotStats) {
    if (!everHadData || millis() - lastDataMs > DATA_TIMEOUT_MS) {
      shown[CPU] = shown[RAM] = shown[GPU] = 0;   // sweep up from zero after idle
    }
    lastDataMs = millis();
    everHadData = true;
  }
}

static void readSerial() {
  while (PC.available()) {
    char c = (char)PC.read();
    if (c == '\n') {
      lineBuf[lineLen] = '\0';
      if (lineLen) handleLine(lineBuf);
      lineLen = 0;
    } else if (lineLen < sizeof(lineBuf) - 1) {
      lineBuf[lineLen++] = c;
    } else {
      lineLen = 0;
    }
  }
}

// ---------------- button ----------------

static void readButton(uint32_t now) {
  static bool     stable = HIGH, lastRead = HIGH;
  static uint32_t changedAt = 0, pressedAt = 0;
  static bool     holdFired = false;

  bool r = digitalRead(PIN_BUTTON);
  if (r != lastRead) { lastRead = r; changedAt = now; }
  if (now - changedAt < DEBOUNCE_MS || r == stable) {
    if (stable == LOW && !holdFired && now - pressedAt >= HOLD_MS) {
      holdFired = true;
      setBrightness(briLevel + 1, true);
    }
    return;
  }
  stable = r;
  if (stable == LOW) { pressedAt = now; holdFired = false; }
  else if (!holdFired) nextPreset();
}

// ---------------- setup / loop ----------------

void setup() {
  PC.begin(115200);
  PC.setTxTimeoutMs(0);       // never block if no computer is listening

  Adafruit_NeoPixel onboard(1, PIN_ONBOARD_RGB, NEO_GRB + NEO_KHZ800);
  onboard.begin();
  onboard.clear();
  onboard.show();

  pinMode(PIN_BUTTON, INPUT_PULLUP);

  prefs.begin("portal", false);
  source[0] = prefs.getUChar("lsrc", CPU) % 3;
  source[1] = prefs.getUChar("rsrc", GPU) % 3;
  briLevel = prefs.getUChar("bri", 2) % 4;
  theme    = prefs.getUChar("theme", 0) ? 1 : 0;
  accent   = prefs.getUInt("accent", 0xFFFFFF) & 0xFFFFFF;
  if (!accent) accent = 0xFFFFFF;
  idleStyle = prefs.getUChar("idle", 0) % 3;
  speed    = prefs.getUChar("speed", 1) % 3;
  alertOn  = prefs.getUChar("alert", 1) != 0;
  dimRing  = prefs.getUChar("dim", 1) != 0;
  peakOn   = prefs.getUChar("peak", 0) != 0;

  strip.begin();
  applyBrightness();
  strip.clear();
  strip.show();
}

void loop() {
  static uint32_t lastFrame = 0;
  uint32_t now = millis();

  readSerial();
  readButton(now);

  if (now - lastFrame < FRAME_MS) return;
  float dt = (now - lastFrame) / 1000.0f;
  lastFrame = now;

  float k = dt * EASING_LEVELS[speed];
  if (k > 1) k = 1;
  for (uint8_t i = 0; i < 3; i++) shown[i] += (target[i] - shown[i]) * k;

  bool live = everHadData && (now - lastDataMs < DATA_TIMEOUT_MS);

  if (overlay != OV_NONE && (int32_t)(overlayUntil - now) > 0) {
    drawOverlay();
  } else {
    overlay = OV_NONE;
    if (live) drawGauge(now);
    else drawIdle(now);
  }
  strip.show();
}
