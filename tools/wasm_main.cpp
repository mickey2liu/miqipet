// The real firmware sketch as WebAssembly, for the desktop pet and the settings preview.
// Same shim as tools/preview/harness.cpp; the difference is who drives the clock: the page sets
// g_host_ms from performance.now() before every loop(), so the sketch's own delay() (which only
// advances the virtual clock) is overwritten on the next step.
//
//   clawd_begin()          setup()
//   clawd_feed(line)       one NDJSON line, as if it came over the serial port
//   clawd_step(ms)         set the clock, run loop() once; 1 when it pushed a new frame
//   clawd_frame()          the 240x240 RGB565 frame buffer of the last push
//   clawd_alert()          the most urgent alerting session: 0 none, else (mood << 16) | RGB565 of
//                          the theme's colour for it (error beats waiting), for the pet's border
//   clawd_theme(id)        switch theme without the on-screen notice a cfg line shows (the style
//                          preview and a pet with its own style); unknown ids fall back to theme 1
//   clawd_use(theme, n)    same for a theme loaded from a style package whose SKINS has n agents
//   clawd_gaze(x, y)       where the squad looks, -1..1 on each axis (y down), 0 0 straight ahead:
//                          the pet's eyes follow the mouse (app.py reads the mouse, the page can't)
//   clawd_hit(x, y)        the id of the session drawn under screen pixel (x, y) in the last frame,
//                          "" when none: the pet's hover banner and click-to-jump. Built from the
//                          hostCreature() records (theme.h, CLAWD_HOST): drawCreature and arcade's
//                          agent() report every creature's torso box; the box is matched to a
//                          session (or one of its followers) by src, colour and state time. Loose
//                          on purpose: a near miss within HIT_NEAR px counts, and a page with one
//                          session answers it anywhere
#include <Arduino.h>
#include <SPI.h>
#include <Preferences.h>

#include <emscripten/emscripten.h>

#include <map>
#include <string>

unsigned long g_host_ms = 0;
HostSerial Serial;
HostSPI SPI;
int g_host_rotation = -1;
int g_host_blk_pin = -1, g_host_blk_duty = -2, g_host_blk_bits = 0;
std::map<std::string, uint8_t> g_host_nvs;
int g_host_nvs_writes = 0;

static const uint16_t* g_frame = nullptr;
static bool g_pushed = false;

void host_frame(const uint16_t* buf, int, int) {
  g_frame = buf;
  g_pushed = true;
}

// Declared below, after the sketch (it reads the session table)
void hostCreature(const char* src, uint8_t color, unsigned long sinceMs, int16_t x, int16_t y, int16_t w, int16_t h);

// Without a define (the app's web/clawd.js) THEMES[] has every theme. CLAWD_SITE (site/clawd.js):
// THEME_TABLE_SITE only, the themes the website shows; the others are not linked. theme.h has
// #pragma once, so including it first and redefining THEME_TABLE changes the sketch's THEMES[].
#ifdef CLAWD_SITE
#include "theme.h"
#undef THEME_TABLE
#define THEME_TABLE(X) THEME_TABLE_SITE(X)
#endif

#include "miqipet.ino"

// ── Hit testing: where the creatures were in the last frame ──
#define HIT_MAX   (MAX_SESSIONS * (MAX_FOLLOWERS + 1))
#define HIT_PAD   4      // a click this close to a torso box is on it
#define HIT_NEAR  28     // else the nearest torso centre within this many px

struct HitBox { char id[9]; int16_t x, y, w, h; };
static HitBox g_hitBuilding[HIT_MAX], g_hitShown[HIT_MAX];
static int g_hitBuildingN = 0, g_hitShownN = 0;
static char g_hitAnswer[9];

// Which session drew this creature: its own, or one of its followers' (they share src and colour)
static const Session* sessionOfCreature(const char* src, uint8_t color, unsigned long sinceMs) {
  for (uint8_t i = 0; i < sessionCount; i++) {
    const Session& s = sessions[i];
    if (s.color != color || strcmp(s.src, src)) continue;
    if (s.moodSinceMs == sinceMs) return &s;
    for (uint8_t f = 0; f < s.followerCount; f++) {
      if (s.followers[f].moodSinceMs == sinceMs) return &s;
    }
  }
  return nullptr;
}

void hostCreature(const char* src, uint8_t color, unsigned long sinceMs, int16_t x, int16_t y, int16_t w, int16_t h) {
  if (g_hitBuildingN >= HIT_MAX) return;
  const Session* s = sessionOfCreature(src, color, sinceMs);
  if (!s) return;
  HitBox& b = g_hitBuilding[g_hitBuildingN++];
  strncpy(b.id, s->id, sizeof(b.id) - 1);
  b.id[sizeof(b.id) - 1] = 0;
  b.x = x; b.y = y; b.w = w; b.h = h;
}

extern "C" {

EMSCRIPTEN_KEEPALIVE void clawd_begin() { setup(); }

EMSCRIPTEN_KEEPALIVE void clawd_feed(const char* line) {
  // loop() reads everything available, so whatever is left is old: start the buffer over
  if (Serial.rxPos >= Serial.rx.size()) {
    Serial.rx.clear();
    Serial.rxPos = 0;
  }
  Serial.rx.append(line);
  Serial.rx.push_back('\n');
}

EMSCRIPTEN_KEEPALIVE int clawd_step(uint32_t ms) {
  g_host_ms = ms;
  g_pushed = false;
  g_hitBuildingN = 0;
  loop();
  if (g_pushed) {   // the creatures of the frame now on screen; a step without a frame draws nothing
    memcpy(g_hitShown, g_hitBuilding, sizeof(HitBox) * g_hitBuildingN);
    g_hitShownN = g_hitBuildingN;
  }
  return g_pushed;
}

EMSCRIPTEN_KEEPALIVE const char* clawd_hit(int x, int y) {
  g_hitAnswer[0] = 0;
  if (x < 0 || y < 0 || x >= DISP_W || y >= DISP_H) return g_hitAnswer;
  long best = (long)HIT_NEAR * HIT_NEAR + 1;
  const HitBox* near = nullptr;
  for (int i = 0; i < g_hitShownN; i++) {
    const HitBox& b = g_hitShown[i];
    if (x >= b.x - HIT_PAD && x < b.x + b.w + HIT_PAD && y >= b.y - HIT_PAD && y < b.y + b.h + HIT_PAD) {
      strcpy(g_hitAnswer, b.id);
      return g_hitAnswer;
    }
    long dx = x - (b.x + b.w / 2), dy = y - (b.y + b.h / 2), d = dx * dx + dy * dy;
    if (d < best) { best = d; near = &b; }
  }
  if (near) {
    strcpy(g_hitAnswer, near->id);
    return g_hitAnswer;
  }
  // One session on this page: it is what the pet shows, wherever the click lands
  uint8_t page = slideTo >= 0 ? slideTo : currentPage;
  uint8_t first = page * T->perPage;
  if (sessionCount > first && sessionCount - first == 1) strcpy(g_hitAnswer, sessions[first].id);
  else if (sessionCount == 1) strcpy(g_hitAnswer, sessions[0].id);
  return g_hitAnswer;
}

EMSCRIPTEN_KEEPALIVE const uint16_t* clawd_frame() { return g_frame; }

EMSCRIPTEN_KEEPALIVE void clawd_theme(int id) {
  const Theme* t = findTheme(id);
  if (!t) t = THEMES[0];
  themeSkins = SKIN_COUNT;
  if (t != T) useTheme(t, millis());
}

// A theme from a style package (a side module): its entry returns the Theme, which never joins THEMES.
// skins is how many agents its SKINS table has (clawd_package_skins(); 7 for a package built before
// that existed, which is also before the eighth agent).
EMSCRIPTEN_KEEPALIVE void clawd_use(const Theme* t, int skins) {
  // A package that says it has no skins, or no sessions per page (paging divides by it), is broken
  if (!t || skins <= 0 || t->perPage == 0) return;
  themeSkins = skins < SKIN_COUNT ? skins : SKIN_COUNT;
  if (t != T) useTheme(t, millis());
}

EMSCRIPTEN_KEEPALIVE void clawd_gaze(int x, int y) {
  gaze.x = x < 0 ? -1 : x > 0 ? 1 : 0;
  gaze.y = y < 0 ? -1 : y > 0 ? 1 : 0;
}

EMSCRIPTEN_KEEPALIVE uint32_t clawd_alert() {
  Mood worst = MOOD_UNKNOWN;
  for (uint8_t i = 0; i < sessionCount; i++) {
    if (!isAlerting(sessions[i])) continue;
    if (sessions[i].mood == MOOD_ERROR || worst == MOOD_UNKNOWN) worst = sessions[i].mood;
  }
  if (worst == MOOD_UNKNOWN) return 0;
  return ((uint32_t)worst << 16) | stateColor(worst);
}

}  // extern "C"
