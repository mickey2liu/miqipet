// Theme orbit, 太空站: a pixel space station orbiting Earth. Each session is a module on the
// station's truss with one round porthole; the agent floats inside it, and a plate under the porthole
// carries its agent tag and title. A module's state shows in its signal lamp, its porthole rim, a badge
// on the hull and what happens on the hull's roof: a radar dish turning (thinking), a robot arm
// welding (working), an amber "?" sign (waiting), fireworks (done), smoke and sparks (error). A
// sleeping module turns its cabin lights off and the Earth under it turns to its night side, with
// city lights. Subagents are tiny astronauts tethered to the roof.
// Four modules a page, two rows of two on one truss; two sessions get two tall modules, one gets a
// close-up of a big porthole. Pages change as the station moves along its orbit: Earth and the stars
// slide while the next modules swing in from the right; beacons on the Earth show the page. Nobody
// connected: an empty docking port and 等待对接.
// Everything is a pure function of `now` and the session table, so there is no enter hook. The
// theme's own periods divide 1200 ms (the idle float is 2400), so previews close over the squad
// scene's 7200 ms and the solo scene's 6000.
#include "theme.h"

// Palette. The cabin is dark so light agents read in it; sleepers fade halfway to NIGHT.
#define SPACE   RGB(8, 12, 32)
#define STAR    RGB(236, 242, 250)
#define HULL    RGB(184, 194, 210)
#define HULL_DK RGB(104, 116, 138)
#define INK     RGB(14, 16, 28)
#define CABIN   RGB(36, 56, 96)      // lit cabin; also the land on Earth's night side
#define NIGHT   RGB(12, 22, 52)      // dark cabin, the night ocean
#define OCEAN   RGB(28, 96, 182)
#define LAND    RGB(58, 150, 86)
#define SPARK   RGB(255, 228, 96)    // working, welding sparks, city lights
#define AMBER   RGB(255, 160, 0)     // waiting
#define RED     RGB(255, 72, 72)
#define GREEN   RGB(40, 212, 128)    // done: the docking light
#define BLUE    RGB(100, 168, 255)   // thinking; the atmosphere
#define ORANGE  RGB(240, 124, 56)
#define MINT    RGB(120, 236, 204)
#define PINK    RGB(255, 128, 186)
#define VIOLET  RGB(176, 140, 255)
#define PEACH   RGB(255, 196, 150)

// Geometry shared by every layout
#define TRUSS_Y   98         // the truss: rails at TRUSS_Y and TRUSS_Y + 5
#define EARTH_CX  120        // Earth: a circle far below the screen, its top at y 198
#define EARTH_CY  548
#define EARTH_R   350
#define ORBIT     480        // Earth's map wraps every ORBIT px; one turn is one cycle of all pages
#define BEACON_Y  230

static const uint8_t ICON_GEAR_A[7]   = {0x08,0x5D,0x3E,0x77,0x3E,0x5D,0x08};
static const uint8_t ICON_GEAR_B[7]   = {0x22,0x1C,0x3E,0x36,0x3E,0x1C,0x22};
static const uint8_t ICON_HAMMER_A[7] = {0x3E,0x3E,0x08,0x08,0x08,0x08,0x00};   // raised
static const uint8_t ICON_HAMMER_B[7] = {0x41,0x3E,0x3E,0x08,0x08,0x08,0x08};   // struck, two sparks
static const uint8_t ICON_ASK[7]      = {0x3E,0x63,0x03,0x0E,0x08,0x00,0x08};
static const uint8_t ICON_CHECK[7]    = {0x00,0x01,0x03,0x46,0x6C,0x38,0x10};
static const uint8_t ICON_CROSS[7]    = {0x63,0x77,0x3E,0x1C,0x3E,0x77,0x63};
static const uint8_t ICON_ZZZ[7]      = {0x7F,0x03,0x06,0x0C,0x18,0x30,0x7F};

// The crew, light on the dark cabin. OC is a hollow frame: the cabin shows through it.
static const Skin SKINS[] = {
  {"CC", {".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB."},
   ORANGE, 0, 0, INK, 0, 11, 2, 8, 2, 3, 7, 2, EYES_SQUARE},
  {"CX", {"..BBBBBBBB..",      // white robot, the knot as a hat
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          "..BBBBBBBB.."},
   STAR, 0, HULL, INK, 0, 11, 3, 7, 2, 3, 7, 2, EYES_SQUARE, true},
  {"OC", {".BBBBBBBBBB.",      // hollow light frame; the eyes sit in dark sockets
          ".B........B.",
          ".B.FF..FF.B.",
          ".B.FF..FF.B.",
          ".B........B.",
          ".B........B.",
          ".BBBBBBBBBB."},
   HULL, 0, INK, STAR, 0, 11, 3, 7, 2, 3, 7, 2, EYES_SQUARE},
  {"PI", {"BBBBBBBBB...",      // pixel P whose counter holds a single eye
          "BBBFFFFBB...",
          "BBBFFFFBB...",
          "BBBFFFFBB...",
          "BBBBBB...BBB",
          "BBBBBB...BBB",
          "BBB......BBB"},
   HULL, 0, INK, STAR, -1, -1, 0, 9, 3, 4, -1, 1, EYES_SQUARE},
  {"DS", {"..........BB",      // whale in profile, tail up, pale belly
          "..BBBBB..BB.",
          ".BBBBBBB.BB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBB..",
          ".AAAAAAA....",
          "..AAAAAA...."},
   BLUE, STAR, 0, INK, 0, -1, 2, 6, 2, 2, -1, 2, EYES_SQUARE},
  {"WB", {".B........B.",      // mint cat with a dark mask
          ".BB......BB.",
          ".BBBBBBBBBB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BBBBBBBBBB."},
   MINT, 0, INK, STAR, 0, 11, 3, 7, 2, 3, 7, 3, EYES_SLASH},
  {"CU", {"....AAAA....",      // isometric cube: brightest top, mid left, dark right
          "..AAAAAAAA..",
          ".BAAAAAAAAF.",
          ".BBBAAAAFFF.",
          ".BBBBBFFFFF.",
          ".BBBBBFFFFF.",
          "...BBBFFF..."},
   HULL, STAR, HULL_DK, INK, 0, 11, 3, 7, 2, 3, 7, 4, EYES_SQUARE},
  {"QD", {"...AAAAA....",      // Qoder: white back, green speech bubble with its tail, a dark slit between
          "..AAAAAABB..",
          ".AAAAFBBBBB.",
          ".AAAFBBBBBB.",
          ".AAAFBBBBBB.",
          "..AAFBBBBBB.",
          "....ABBBB.B."},
   QD_GREEN, STAR, INK, INK, -1, -1, 5, 8, 2, 6, 9, 3, EYES_SQUARE},
  {"AG", {"....FFAA....",      // Antigravity: its logo, a blue arch with a red right shoulder and a green left one; the legs are the arch's feet
          "...FFFAAA...",
          "..FBBBBBBA..",
          "..BBBBBBBB..",
          ".BBB....BBB.",
          ".BBB....BBB.",
          "BBB......BBB"},
   AG_BLUE, AG_RED, AG_GREEN, INK, -1, -1, 0, 9, 3, 3, 7, 2, EYES_SQUARE},
};
static_assert(sizeof(SKINS) / sizeof(SKINS[0]) == SKIN_COUNT, "every theme carries all agents");

// ── Primitives ──────────────────────────────────────────────────
// OX: x origin of the page being drawn. The backdrop (stars, Earth) is always drawn at 0; the page
// change draws the leaving and the arriving page at their own offsets.
static int16_t OX = 0;

// Adafruit's fillRect fills column by column; a wide, flat rectangle is far cheaper row by row
static void rect(int16_t x, int16_t y, int16_t w, int16_t h, uint16_t c) {
  if (w <= 0 || h <= 0) return;
  if (w <= h) {
    canvas.fillRect(x + OX, y, w, h, c);
    return;
  }
  for (int16_t i = 0; i < h; i++) canvas.drawFastHLine(x + OX, y + i, w, c);
}
static inline void line(int16_t x0, int16_t y0, int16_t x1, int16_t y1, uint16_t c) {
  canvas.drawLine(x0 + OX, y0, x1 + OX, y1, c);
}

static void glyph(int16_t x, int16_t y, const uint8_t* rows, uint8_t u, uint16_t c) {
  drawGlyph(x + OX, y, rows, u, c);
}

static void text5x7(const char* s, int16_t x, int16_t y, uint8_t size, uint16_t c) {
  canvas.setTextSize(size);
  canvas.setTextColor(c);
  canvas.setCursor(x + OX, y);
  canvas.print(s);
  canvas.setTextSize(1);
}

// 0 → span → 0 over one period
static int16_t tri(unsigned long t, uint16_t period, int16_t span) {
  int32_t p = t % period, half = period / 2;
  return (p < half ? p : period - p) * span / half;
}

// Integer square root, rounded down. Newton's method from a power of two at or above the root, so it
// takes a handful of steps; constexpr so Earth's outline below is a table built at compile time.
static constexpr int32_t isqrt(int32_t v) {
  if (v <= 0) return 0;
  int32_t x = 1;
  while (x * x < v && x < 46340) x <<= 1;
  int32_t y = (x + v / x) / 2;
  while (y < x) {
    x = y;
    y = (x + v / x) / 2;
  }
  return x;
}

// Pixel discs: row dy of radius r spans the largest w with w*w <= r*r + r - dy*dy (the + r keeps the
// outline round, not pointed). Walked outwards from the middle row, so no square roots per frame.
static void narrow(int16_t& w, int32_t lim, int16_t dy) {
  while ((int32_t)w * w > lim - (int32_t)dy * dy) w--;
}

static void disc(int16_t cx, int16_t cy, int16_t r, uint16_t c) {
  const int32_t lim = (int32_t)r * r + r;
  int16_t w = r;
  for (int16_t dy = 0; dy <= r; dy++) {
    narrow(w, lim, dy);
    rect(cx - w, cy + dy, 2 * w + 1, 1, c);
    if (dy) rect(cx - w, cy - dy, 2 * w + 1, 1, c);
  }
}

// Disc ro minus disc ri: the same rows disc() fills, so rings drawn this way nest without gaps
static void band(int16_t cx, int16_t cy, int16_t ro, int16_t ri, uint16_t c) {
  const int32_t lo = (int32_t)ro * ro + ro, li = (int32_t)ri * ri + ri;
  int16_t wo = ro, wi = ri;
  for (int16_t dy = 0; dy <= ro; dy++) {
    narrow(wo, lo, dy);
    for (int8_t sgn = 1; sgn >= (dy ? -1 : 1); sgn -= 2) {
      int16_t y = cy + sgn * dy;
      if (dy > ri) {
        rect(cx - wo, y, 2 * wo + 1, 1, c);
        continue;
      }
      if (sgn > 0) narrow(wi, li, dy);
      rect(cx - wo, y, wo - wi, 1, c);
      rect(cx + wi + 1, y, wo - wi, 1, c);
    }
  }
}

static void rounded(int16_t x, int16_t y, int16_t w, int16_t h, uint16_t c) {
  rect(x + 1, y, w - 2, h, c);
  rect(x, y + 1, w, h - 2, c);
}

static Mood shown(const Session& s) { return s.mood == MOOD_UNKNOWN ? MOOD_IDLE : s.mood; }

static int16_t wrap(int16_t v, int16_t period) { return ((v % period) + period) % period; }

// ── Backdrop: stars and Earth, drawn at screen coordinates ──────

static const struct { uint8_t x, y, phase; } STARS[] = {
  {8, 6, 0}, {44, 14, 3}, {77, 4, 1}, {103, 19, 2}, {139, 9, 0}, {171, 3, 3}, {199, 16, 1}, {229, 8, 2},
  {20, 38, 1}, {61, 47, 2}, {118, 33, 3}, {157, 44, 0}, {213, 36, 3}, {3, 70, 2}, {89, 64, 0},
  {235, 62, 1}, {33, 112, 3}, {121, 116, 1}, {204, 108, 2}, {12, 150, 0}, {66, 137, 1}, {178, 140, 3},
  {230, 158, 0}, {98, 176, 2}, {148, 186, 1}, {40, 190, 3}, {216, 188, 2}, {182, 74, 0}, {50, 86, 2},
};

// Stars drift at half Earth's speed. A star twinkles to a cross now and then, 1200 ms a cycle.
static void stars(int16_t off, unsigned long now) {
  int16_t shift = off / 2;
  for (const auto& st : STARS) {
    int16_t x = wrap(st.x - shift, DISP_W);
    uint8_t p = (now / 300 + st.phase) % 4;
    if (p == 0 && st.phase % 2 == 0) {
      canvas.fillRect(x - 1, st.y, 3, 1, STAR);
      canvas.fillRect(x, st.y - 1, 1, 3, STAR);
    } else {
      canvas.fillRect(x, st.y, 1, 1, p == 2 ? HULL_DK : STAR);
    }
  }
}

// Earth's map in (u, depth below the surface), u wrapping every ORBIT px
struct Run { int16_t u0, u1; uint8_t d0, d1; };
// Each continent top to bottom in bands two rows deep, so its coast steps finely
static const Run LANDS[] = {
  {40, 61, 2, 4}, {22, 70, 4, 6}, {20, 75, 6, 8}, {20, 75, 8, 10}, {14, 78, 10, 12}, {9, 85, 12, 14},
  {13, 88, 14, 16}, {16, 87, 16, 18}, {14, 91, 18, 20}, {18, 94, 20, 22}, {25, 94, 22, 24}, {25, 96, 24, 26},
  {26, 97, 26, 28}, {33, 93, 28, 30}, {37, 89, 30, 32}, {36, 88, 32, 34}, {41, 84, 34, 36}, {47, 80, 36, 38},
  {49, 75, 38, 40}, {51, 70, 40, 42},
  {158, 178, 1, 3}, {146, 183, 3, 5}, {149, 188, 5, 7}, {146, 190, 7, 9}, {138, 200, 9, 11},
  {142, 206, 11, 13}, {149, 206, 13, 15}, {148, 207, 15, 17}, {150, 214, 17, 19}, {158, 216, 19, 21},
  {161, 213, 21, 23}, {159, 213, 23, 25}, {164, 213, 25, 27}, {170, 208, 27, 29}, {170, 206, 29, 31},
  {170, 206, 31, 33}, {176, 203, 33, 35}, {179, 198, 35, 37}, {176, 195, 37, 39}, {177, 192, 39, 41},
  {181, 187, 41, 42},
  {277, 296, 3, 5}, {268, 299, 5, 7}, {259, 307, 7, 9}, {257, 313, 9, 11}, {255, 319, 11, 13},
  {252, 329, 13, 15}, {251, 333, 15, 17}, {257, 327, 17, 19}, {259, 324, 19, 21}, {262, 325, 21, 23},
  {267, 322, 23, 25}, {272, 314, 25, 27}, {274, 313, 27, 29}, {277, 313, 29, 31}, {284, 305, 31, 33},
  {286, 300, 33, 35}, {288, 302, 35, 36},
  {394, 407, 1, 3}, {381, 401, 3, 5}, {373, 413, 5, 7}, {373, 424, 7, 9}, {373, 428, 9, 11},
  {365, 436, 11, 13}, {364, 444, 13, 15}, {370, 444, 15, 17}, {371, 443, 17, 19}, {367, 448, 19, 21},
  {370, 454, 21, 23}, {377, 449, 23, 25}, {378, 445, 25, 27}, {380, 446, 27, 29}, {390, 442, 29, 31},
  {395, 436, 31, 33}, {394, 434, 33, 35}, {398, 433, 35, 37}, {405, 425, 37, 39}, {404, 420, 39, 41},
  {403, 417, 41, 42},
};
static const Run CLOUDS[] = {
  {96, 126, 2, 4}, {104, 142, 4, 6}, {222, 252, 9, 11}, {330, 372, 4, 6}, {344, 360, 6, 8},
  {446, 474, 13, 15}, {470, 490, 22, 24},
};
static const struct { int16_t u; uint8_t d; } CITIES[] = {
  {30, 6}, {52, 14}, {68, 25}, {88, 17}, {60, 37}, {162, 9}, {186, 19}, {198, 11}, {190, 33},
  {280, 8}, {300, 16}, {314, 25}, {392, 11}, {412, 22}, {430, 14}, {418, 36}, {20, 15}, {170, 24},
};

// Earth's top edge in every column (r*r + r keeps the apex from sticking up one pixel)
struct Outline {
  int16_t y[DISP_W];
  constexpr Outline() : y() {
    for (int32_t x = 0; x < DISP_W; x++) {
      y[x] = EARTH_CY - isqrt((int32_t)EARTH_R * EARTH_R + EARTH_R - (x - EARTH_CX) * (x - EARTH_CX));
    }
  }
};
static constexpr Outline EARTH_TOP{};

static int16_t surfaceY(int16_t x) { return EARTH_TOP.y[x]; }

// First row of the night side in column x. night: bit 0 the left half, bit 1 the right half, each
// with a slanted terminator through the middle of the screen.
static int16_t nightTop(int16_t x, uint8_t night) {
  if (night == 3) return 0;
  int16_t y = DISP_H;
  if (night & 1) y = min<int16_t>(y, 200 - 2 * (120 - x));
  if (night & 2) y = min<int16_t>(y, 200 - 2 * (x - 120));
  return max<int16_t>(y, 0);
}

// Rows [a, b) of column x: day colour above yn, night colour from yn
static void split(int16_t x, int16_t a, int16_t b, int16_t yn, uint16_t day, uint16_t dark) {
  if (b > DISP_H) b = DISP_H;
  if (a >= b) return;
  int16_t m = constrain(yn, a, b);
  if (m > a) canvas.fillRect(x, a, 1, m - a, day);
  if (b > m) canvas.fillRect(x, m, 1, b - m, dark);
}

static void earth(int16_t off, uint8_t night, unsigned long now) {
  for (int16_t x = 0; x < DISP_W; x++) {
    int16_t ys = surfaceY(x), yn = nightTop(x, night);
    split(x, ys - 2, ys, yn <= ys ? 0 : DISP_H, BLUE, CABIN);   // the atmosphere's rim
    split(x, ys, DISP_H, yn, OCEAN, NIGHT);
    int16_t u = wrap(x + off, ORBIT);
    int16_t a = -1, b = -1;                                     // bands that touch are drawn as one
    for (const Run& r : LANDS) {
      if (u < r.u0 || u >= r.u1) continue;
      if (r.d0 == b) { b = r.d1; continue; }
      if (a >= 0) split(x, ys + a, ys + b, yn, LAND, CABIN);
      a = r.d0;
      b = r.d1;
    }
    if (a >= 0) split(x, ys + a, ys + b, yn, LAND, CABIN);
    for (const Run& r : CLOUDS) {
      int16_t cu = r.u1 > ORBIT && u < r.u1 - ORBIT ? u + ORBIT : u;
      if (cu >= r.u0 && cu < r.u1) split(x, ys + r.d0, min<int16_t>(ys + r.d1, yn), DISP_H, STAR, STAR);
    }
  }
  for (uint8_t i = 0; i < sizeof(CITIES) / sizeof(CITIES[0]); i++) {   // lights on the night side
    int16_t x = wrap(CITIES[i].u - off, ORBIT);
    if (x >= DISP_W) continue;
    int16_t y = surfaceY(x) + CITIES[i].d;
    if (y < nightTop(x, night) || y >= DISP_H || (now / 300 + i) % 4 == 0) continue;
    canvas.fillRect(x, y, 1, 1, SPARK);
  }
}

static void backdrop(int16_t off, uint8_t night, unsigned long now) {
  canvas.fillRect(0, 0, DISP_W, DISP_H, SPACE);
  stars(off, now);
  earth(off, night, now);
}

// ── Layout ──────────────────────────────────────────────────────
// A module: its hull, the porthole in it, the plate inside the hull's bottom, and the band of space
// above the hull where its gadgets (right) and tethered subagents (left) are.
struct Slot {
  int16_t hx, hy, hw, hh;     // hull
  int16_t cx, cy, ro, ri;     // porthole: outer edge of the rim, radius of the glass
  uint8_t u, k, lk, fu;       // creature, roof gadgets, lamp and badge, subagents
  int16_t zy, zh;             // the band above the roof
  int16_t mx0, mx1;           // subagents' x range in it
  int16_t gx0, gx1;           // gadgets' x range
  int16_t py, ph;             // plate
  bool word;                  // the plate also names the state
};

static Slot slotOf(uint8_t i, uint8_t n) {
  Slot L = {};
  if (n <= 1) {                // the close-up: one big porthole
    L = {20, 34, 200, 148, 120, 96, 58, 50, 6, 2, 2, 2, 0, 34, 26, 112, 128, 214, 161, 18, true};
  } else if (n == 2) {         // two tall modules side by side
    int16_t hx = i ? 124 : 6;
    L = {hx, 40, 110, 156, (int16_t)(hx + 55), 112, 44, 37, 4, 2, 1, 2, 0, 40,
         (int16_t)(hx + 2), (int16_t)(hx + 58), (int16_t)(hx + 62), (int16_t)(hx + 108), 179, 15, false};
  } else {                     // two rows of two: the top row sits on the truss, the bottom row hangs from it
    uint8_t r = i / 2;
    int16_t hx = i % 2 ? 124 : 6, hy = r ? 128 : 26, zy = r ? TRUSS_Y + 6 : 0;
    L = {hx, hy, 110, 68, (int16_t)(hx + 55), (int16_t)(hy + 26), 23, 19, 2, 2, 1, 1, zy, (int16_t)(hy - zy),
         (int16_t)(hx + 2), (int16_t)(hx + 48), (int16_t)(hx + 62), (int16_t)(hx + 108), (int16_t)(hy + 53), 13, false};
  }
  return L;
}

static uint8_t onPage(uint8_t p) {
  uint8_t first = p * T->perPage;
  return sessionCount > first ? min<int>(sessionCount - first, T->perPage) : 0;
}

// Which halves of Earth are on the night side: under each sleeping module's column
static uint8_t nightOf(uint8_t first, uint8_t n) {
  uint8_t night = 0;
  for (uint8_t i = 0; i < n; i++) {
    if (shown(sessions[first + i]) != MOOD_SLEEPING) continue;
    night |= n == 1 ? 3 : 1 << (i % 2);
  }
  return night;
}

// ── The station's structure ─────────────────────────────────────

static void truss() {
  rect(0, TRUSS_Y, DISP_W, 1, HULL);
  rect(0, TRUSS_Y + 5, DISP_W, 1, HULL);
  for (int16_t x = 0; x < DISP_W; x += 8) {
    line(x, TRUSS_Y + 1, x + 4, TRUSS_Y + 4, HULL_DK);
    line(x + 4, TRUSS_Y + 4, x + 7, TRUSS_Y + 1, HULL_DK);
  }
}

// A solar wing: dark cells in a frame, on a short boom from the truss
static void wing(int16_t x, int16_t y, int16_t w, int16_t h) {
  rect(x + w / 2 - 1, y + h, 2, TRUSS_Y - y - h, HULL_DK);
  rect(x, y, w, h, HULL_DK);
  for (int16_t cy = y + 1; cy + 4 <= y + h; cy += 5) {
    rect(x + 1, cy, w / 2 - 1, 4, OCEAN);
    rect(x + w / 2 + 1, cy, w - w / 2 - 2, 4, OCEAN);
  }
}

// A box with rounded corners: fill inside, a one-pixel edge round it. The corners are stairs: row i
// from the top (and from the bottom) is inset by inset[i].
static void box(int16_t x, int16_t y, int16_t w, int16_t h, const uint8_t* inset, uint8_t n, uint16_t fill,
                uint16_t edge) {
  rect(x + 1, y + n, w - 2, h - 2 * n, fill);
  rect(x, y + n, 1, h - 2 * n, edge);
  rect(x + w - 1, y + n, 1, h - 2 * n, edge);
  for (uint8_t i = 0; i < n; i++) {
    int16_t in = inset[i], step = i ? max<int16_t>(inset[i - 1] - in, 1) : w - 2 * in;
    for (int16_t yy : {(int16_t)(y + i), (int16_t)(y + h - 1 - i)}) {
      if (i) rect(x + in + step, yy, w - 2 * (in + step), 1, fill);
      rect(x + in, yy, step, 1, edge);
      if (i) rect(x + w - in - step, yy, step, 1, edge);
    }
  }
}

static const uint8_t CORNER_S[4] = {4, 2, 1, 1};
static const uint8_t CORNER_L[6] = {7, 4, 3, 2, 1, 1};

static void hullShape(const Slot& L) {
  int16_t r = L.lk > 1 ? 10 : 6;
  if (L.lk > 1) box(L.hx, L.hy, L.hw, L.hh, CORNER_L, 6, HULL, INK);
  else box(L.hx, L.hy, L.hw, L.hh, CORNER_S, 4, HULL, INK);
  rect(L.hx + r, L.hy + 2, L.hw - 2 * r, 1, STAR);                      // light along the top
  rect(L.hx + L.hw - 4, L.hy + r, 2, L.hh - 2 * r, HULL_DK);             // shade on the far side
  rect(L.hx + 2, L.cy, L.hw - 4, 1, HULL_DK);                            // panel seams
  rect(L.hx + 2, L.py - 3, L.hw - 4, 1, HULL_DK);
  int16_t s1 = L.hx + (L.cx - L.ro - L.hx) / 2, s2 = L.cx + L.ro + (L.hx + L.hw - L.cx - L.ro) / 2;
  rect(s1, L.hy + 2 + 6 * L.lk, 1, L.py - L.hy - 5 - 6 * L.lk, HULL_DK);
  rect(s2, L.hy + 2 + 6 * L.lk, 1, L.py - L.hy - 5 - 6 * L.lk, HULL_DK);
}

// ── A module ────────────────────────────────────────────────────

static const int8_t BOLT[8][2] = {{100, 0}, {71, 71}, {0, 100}, {-71, 71}, {-100, 0}, {-71, -71}, {0, -100}, {71, -71}};

static void porthole(const Session& s, const Slot& L, Mood m, bool alert, unsigned long now) {
  const bool dark = m == MOOD_SLEEPING;
  const uint8_t u = L.u;
  disc(L.cx, L.cy, L.ri, dark ? NIGHT : CABIN);
  const Skin& skin = skinFor(s.src);
  int16_t x = L.cx - 6 * u, feet = L.cy + 9 * u / 2 + (skin.knotHat ? u : 0);
  switch (m) {
    case MOOD_IDLE:     feet += tri(now, 2400, u + 1) - (u + 1) / 2; break;   // weightless: drifts up and down
    case MOOD_THINKING: feet -= (now / 600) % 2; break;
    case MOOD_SLEEPING: feet = L.cy + L.ri * 6 / 10; break;
    default: break;
  }
  bool tint = m == MOOD_WAITING && alert && (now / 300) % 2;
  drawCreature(s.src, s.color, m, s.moodSinceMs, tint, x + OX, feet, u, now);
  if (dark) {                                       // z's drifting up in the dark
    uint8_t sz = u >= 4 ? 2 : 1;
    for (uint8_t i = 0; i < 3; i++) {
      unsigned long t = (now + i * 400) % 1200;
      text5x7("z", L.cx + 3 * u + i * 3 * sz, L.cy - 2 * u - (int16_t)(t * (L.ri / 2) / 1200), sz,
              t < 900 ? STAR : HULL_DK);
    }
  } else {                                          // glints on the glass
    int16_t gx = L.cx + L.ri * 4 / 10, gy = L.cy - L.ri * 8 / 10, w = u >= 4 ? 2 : 1;
    for (int16_t i = 0; i < L.ri / 5; i++) rect(gx + i, gy + i, w, 1, STAR);
    for (int16_t i = 0; i < L.ri / 8; i++) rect(gx + 4 * w + i, gy + i, w, 1, STAR);
  }
  // The rim, drawn last so nothing in the cabin spills over it
  uint16_t rim = HULL_DK;
  if (m == MOOD_WAITING) rim = alert && (now / 300) % 2 ? STAR : AMBER;
  if (m == MOOD_ERROR) rim = alert && (now / 300) % 2 ? HULL_DK : RED;
  band(L.cx, L.cy, L.ro, L.ro - 1, INK);
  band(L.cx, L.cy, L.ro - 1, L.ri + 1, rim);
  band(L.cx, L.cy, L.ri + 1, L.ri, INK);
  int16_t br = (L.ro + L.ri) / 2, bs = L.lk;
  for (const auto& b : BOLT) {
    rect(L.cx + b[0] * br / 100 - bs / 2, L.cy + b[1] * br / 100 - bs / 2, bs, bs, rim == HULL_DK ? HULL : INK);
  }
}

// The signal lamp in the hull's top-left corner
static void lamp(const Slot& L, Mood m, bool alert, unsigned long now) {
  const int16_t s = 5 * L.lk + 2, x = L.hx + 3 + L.lk, y = L.hy + 3 + L.lk;
  uint16_t c = HULL_DK;
  switch (m) {
    case MOOD_IDLE:     if (now % 1200 < 300) c = STAR; break;              // a navigation blink
    case MOOD_THINKING: c = BLUE; break;
    case MOOD_WORKING:  c = SPARK; break;
    case MOOD_WAITING:  c = !alert || (now / 300) % 2 == 0 ? AMBER : HULL_DK; break;
    case MOOD_DONE:     c = GREEN; break;
    case MOOD_ERROR:    c = !alert || (now / 300) % 2 == 0 ? RED : HULL_DK; break;
    default: break;                                                         // sleeping: off
  }
  rect(x, y, s, s, INK);
  rect(x + 1, y + 1, s - 2, s - 2, c);
  if (c != HULL_DK && L.lk > 1) rect(x + 2, y + 2, 2, 2, STAR);
}

// The state badge in the hull's top-right corner
static void badge(const Slot& L, Mood m, unsigned long now) {
  const uint8_t* g;
  uint16_t bg = INK, fg;
  switch (m) {
    case MOOD_THINKING: g = iconFor(m, now); fg = BLUE; break;
    case MOOD_WORKING:  g = iconFor(m, now); fg = SPARK; break;
    case MOOD_WAITING:  g = ICON_ASK; bg = AMBER; fg = INK; break;
    case MOOD_DONE:     g = ICON_CHECK; fg = GREEN; break;
    case MOOD_ERROR:    g = ICON_CROSS; bg = RED; fg = INK; break;
    case MOOD_SLEEPING: g = ICON_ZZZ; fg = HULL; break;
    default: return;
  }
  const int16_t r = 5 * L.lk, x = L.hx + L.hw - 5 - L.lk - r, y = L.hy + 3 + L.lk + r;
  disc(x, y, r + 1, INK);
  disc(x, y, r, bg);
  glyph(x - 3 * L.lk, y - 3 * L.lk, g, L.lk, fg);
}

static const char* const WORDS[7] = {"空闲", "思考中", "工作中", "等你批准", "完成", "出错", "睡眠中"};

// The number plate: agent tag on a dark chip, then the title; amber while waiting
static void plate(const Session& s, const Slot& L, Mood m, bool alert, unsigned long now) {
  const int16_t x = L.hx + 3 + L.lk, w = L.hw - 6 - 2 * L.lk, y = L.py, h = L.ph;
  bool flash = m == MOOD_WAITING && alert && (now / 300) % 2;
  uint16_t bg = m == MOOD_WAITING && !flash ? AMBER : STAR;
  rect(x - 1, y - 1, w + 2, h + 2, INK);
  rect(x, y, w, h, bg);
  int16_t left = x + 2, right = x + w - 3, base = y + h - 3 - (h > 13 ? 1 : 0);
  if (m == MOOD_ERROR) {
    rect(x, y, 3, h, RED);
    left += 2;
  }
  if (s.src[0]) {
    int16_t tw = strlen(s.src) * 6 - 1;
    rect(left, y + 2, tw + 4, h - 4, INK);
    text5x7(s.src, left + 2, y + (h - 7) / 2, 1, bg);
    left += tw + 8;
  }
  if (L.word) {
    const char* word = WORDS[m];
    int16_t ww = labelFont.getUTF8Width(word);
    labelFont.setForegroundColor(INK);
    labelFont.drawUTF8(right - ww + OX, base, word);
    uint16_t dot = m == MOOD_IDLE ? HULL_DK : m == MOOD_WAITING ? INK : stateColor(m);
    rect(right - ww - 9, y + h / 2 - 3, 6, 6, INK);
    rect(right - ww - 8, y + h / 2 - 2, 4, 4, dot);
    right -= ww + 14;
  }
  drawLabel(labelOf(s), left + OX, base, right - left, INK);
}

// ── Roof gadgets ────────────────────────────────────────────────

// A thick segment: the line drawn t times, shifted right and down
static void beam(int16_t x0, int16_t y0, int16_t x1, int16_t y1, uint8_t t, uint16_t c) {
  for (uint8_t i = 0; i < t; i++) {
    line(x0 + i, y0, x1 + i, y1, c);
    line(x0, y0 + i, x1, y1 + i, c);
  }
}

// Thinking: a radar dish on a mast sweeps left, faces us, sweeps right, 1200 ms a turn, pinging
static void radar(int16_t bx, int16_t by, uint8_t k, unsigned long now) {
  rect(bx - 2 * k, by - 2 * k, 5 * k, 2 * k, HULL_DK);
  rect(bx, by - 6 * k, k, 4 * k, HULL_DK);
  const int16_t dy = by - 9 * k;
  uint8_t o = (now / 300) % 4;
  if (o % 2) {                                        // facing us: a round dish with the feed in the middle
    rect(bx - 3 * k, dy - k, 7 * k, 3 * k, STAR);
    rect(bx - 2 * k, dy - 2 * k, 5 * k, 5 * k, STAR);
    rect(bx, dy, k, k, BLUE);
    return;
  }
  int8_t dir = o == 0 ? -1 : 1;                       // in profile: a bowl opening to one side
  int16_t back = bx + k / 2 - dir * k;
  rect(back, dy - 2 * k, k, 5 * k, STAR);
  rect(back + dir * k, dy - 3 * k, k, k, STAR);
  rect(back + dir * k, dy + 3 * k, k, k, STAR);
  int16_t feed = back + dir * 3 * k;
  rect(min(back, feed), dy, 3 * k, 1, HULL);
  rect(feed, dy - k / 2, k, k, BLUE);
  for (uint8_t i = 0; i < 2; i++) {                   // pings going out, near and far in turn
    if ((now / 150 + i) % 2) continue;
    int16_t px = feed + dir * (2 + 2 * i) * k, h = (3 + 2 * i) * k;
    rect(px, dy - h / 2, k, h, BLUE);
  }
}

// Working: a robot arm on the roof welds the hull at tx; the elbow bobs and sparks fly at contact
static void arm(int16_t bx, int16_t by, int16_t tx, uint8_t k, unsigned long now) {
  static const int8_t LIFT[4] = {0, 1, 2, 1};
  uint8_t p = (now / 300) % 4;
  int16_t ex = (bx + tx) / 2, ey = by - 10 * k - LIFT[p] * k, tipY = by - 3 * k - (p == 2 ? k : 0);
  rect(bx - 2 * k, by - 2 * k, 5 * k, 2 * k, HULL_DK);       // the base on the roof
  rect(bx - k, by - 4 * k, 3 * k, 2 * k, HULL);
  beam(bx, by - 4 * k, ex, ey, k + 1, HULL);
  beam(ex, ey, tx, tipY, k + 1, HULL);
  rect(ex - k, ey - k, 2 * k + 2, 2 * k + 2, HULL_DK);       // elbow
  rect(tx - k, tipY, 2 * k + 1, 2 * k, INK);                 // torch
  if (p == 2) return;
  static const int8_t SPARKS[3][4][2] = {{{-2, -1}, {2, -3}, {-4, -3}, {3, 0}},
                                         {{1, -4}, {-3, -1}, {4, -2}, {-1, -5}},
                                         {{-4, 0}, {3, -4}, {0, -3}, {-2, -5}}};
  const auto& sp = SPARKS[(now / 100) % 3];
  for (uint8_t i = 0; i < 4; i++) {
    rect(tx + sp[i][0] * k, tipY + 2 * k + sp[i][1] * k, k, k, i % 2 ? STAR : SPARK);
  }
}

// Waiting: an amber sign with a "?" on a post, bobbing
static void askSign(int16_t gx, int16_t zy, int16_t zh, int16_t by, unsigned long now) {
  const uint8_t gu = zh >= 32 ? 3 : 2;
  const int16_t size = 7 * gu + 4;
  int16_t x = gx - size / 2, y = max<int16_t>(zy + 1, zy + (zh - size) / 2 - 1) - (int16_t)((now / 300) % 2);
  rect(gx - 1, y + size, 2, by - y - size, HULL_DK);
  rounded(x - 1, y - 1, size + 2, size + 2, INK);
  rounded(x, y, size, size, AMBER);
  glyph(x + 2, y + 2, ICON_ASK, gu, INK);
}

// Done: two bursts of fireworks above the roof, 1200 ms each, half a cycle apart
static void fireworks(int16_t cx, int16_t cy, int16_t w, int16_t h, uint8_t k, unsigned long now) {
  static const int8_t DIR[8][2] = {{8, 0}, {6, -6}, {0, -8}, {-6, -6}, {-8, 0}, {-6, 6}, {0, 8}, {6, 6}};
  const int16_t R = min<int16_t>(w / 4, h / 2 - 1 - k);
  for (uint8_t b = 0; b < 2; b++) {
    unsigned long t = (now + b * 600) % 1200;
    if (t >= 900) continue;
    int16_t bx = cx + (b ? R : -R), by = cy + (b ? -k : k);
    if (t < 150) {
      rect(bx - k, by - k, 2 * k + 1, 2 * k + 1, STAR);
      continue;
    }
    int16_t r = 2 + (int32_t)(t - 150) * (R - 2) / 750, s = t < 600 ? k + 1 : k;
    for (uint8_t j = 0; j < 8; j++) {
      rect(bx + DIR[j][0] * r / 8, by + DIR[j][1] * r / 8, s, s, T->pal.confetti[(j + b * 3) % 6]);
    }
  }
}

// Error: smoke pours out of a crack in the roof, with red sparks
static void smoke(int16_t gx, int16_t by, int16_t zh, uint8_t k, unsigned long now) {
  rect(gx - 4 * k, by + 1, 6 * k, k, INK);                   // the crack
  for (uint8_t i = 0; i < 3; i++) {
    unsigned long t = (now + i * 400) % 1200;
    int16_t sz = (2 + t * 2 / 1200) * k, rise = t * (zh - 4 * k) / 1200;
    rounded(gx - 2 * k + t * 4 * k / 1200 - sz / 2, by - rise - sz, sz + 1, sz, t < 800 ? HULL : HULL_DK);
  }
  uint8_t f = (now / 100) % 3;
  rect(gx - 3 * k + f * k, by - k, k, k, RED);
  rect(gx + k - f * k, by - 2 * k - (f % 2) * k, k, k, f == 1 ? SPARK : RED);
}

static void gadget(const Slot& L, Mood m, unsigned long now) {
  const int16_t gx = (L.gx0 + L.gx1) / 2, by = L.hy, k = L.k;
  switch (m) {
    case MOOD_THINKING: radar(gx, by, k, now); break;
    case MOOD_WORKING:  arm(gx + 4 * k, by, gx - 10 * k, k, now); break;
    case MOOD_WAITING:  askSign(gx, L.zy, L.zh, by, now); break;
    case MOOD_DONE:     fireworks(gx, L.zy + L.zh / 2, L.gx1 - L.gx0, L.zh, k, now); break;
    case MOOD_ERROR:    smoke(gx, by, L.zh, k, now); break;
    default: break;
  }
}

// Subagents: tiny astronauts on tethers above the roof, "+N" when they don't fit
static void mates(const Session& s, const Slot& L, unsigned long now) {
  uint8_t n = s.followerCount;
  if (!n) return;
  const uint8_t fu = L.fu;
  const int16_t pitch = 12 * fu + 2, room = L.mx1 - L.mx0;
  uint8_t fit = max<int16_t>(room / pitch, 1);
  uint8_t shown = n <= fit ? n : fit - 1, extra = n - shown;
  int16_t total = shown * pitch + (extra ? 14 : 0), x0 = L.mx0 + (room - total) / 2;
  int16_t feet0 = L.zy + L.zh / 2 + 9 * fu / 2 - 1;
  for (uint8_t i = 0; i < shown; i++) {
    const Follower& f = s.followers[i];
    unsigned long age = now - f.bornMs;
    int16_t x = x0 + i * pitch, drop = age < 400 ? (400 - age) / 40 * fu : 0;
    int16_t feet = feet0 + tri(now + i * 300, 1200, 2 * fu) - fu - drop;
    line(x + 6 * fu + (x + 6 * fu < L.cx ? 3 : -3), L.hy - 1, x + 6 * fu, feet - 1, HULL_DK);   // the tether
    drawCreature(s.src, s.color, f.mood, f.moodSinceMs, f.mood == MOOD_WAITING, x + OX, feet, fu, now + i * 110);
  }
  if (extra) {
    char more[5];
    snprintf(more, sizeof(more), "+%u", extra);
    text5x7(more, x0 + shown * pitch + 1, feet0 - 4 * fu - 3, 1, STAR);
  }
}

static void module(const Session& s, const Slot& L, unsigned long now) {
  Mood m = shown(s);
  bool alert = isAlerting(s);
  hullShape(L);
  porthole(s, L, m, alert, now);
  lamp(L, m, alert, now);
  badge(L, m, now);
  plate(s, L, m, alert, now);
  gadget(L, m, now);
  mates(s, L, now);
}

// The free berth of a three-module page: a docking ring on a stub hanging from the truss
static void freeBerth(const Slot& L) {
  rect(L.cx - 4, TRUSS_Y + 6, 8, 18, HULL_DK);
  disc(L.cx, L.hy + 14, 13, INK);
  band(L.cx, L.hy + 14, 12, 8, HULL_DK);
  disc(L.cx, L.hy + 14, 7, SPACE);
  for (const auto& b : BOLT) rect(L.cx + b[0] * 10 / 100, L.hy + 14 + b[1] * 10 / 100, 1, 1, HULL);
}

// One page's station at OX: the truss and its modules
static void station(uint8_t first, uint8_t n, unsigned long now) {
  truss();
  if (n == 1) {
    wing(2, 70, 16, 24);
    wing(222, 70, 16, 24);
    module(sessions[first], slotOf(0, 1), now);
    return;
  }
  if (n == 2) {
    for (uint8_t i = 0; i < 2; i++) module(sessions[first + i], slotOf(i, 2), now);
    return;
  }
  for (uint8_t i = 0; i < 4; i++) {
    Slot L = slotOf(i, 4);
    if (i < 2) rect(L.cx - 6, L.hy + L.hh, 12, TRUSS_Y - L.hy - L.hh, HULL_DK);   // top row: on the truss
    else rect(L.cx - 4, TRUSS_Y + 6, 8, L.hy - TRUSS_Y - 6, HULL_DK);            // bottom row: hanging
    if (i < n) module(sessions[first + i], L, now);
    else freeBerth(L);
  }
}

// Beacons on the Earth, one per page; another page's beacon blinks while it has an alerting module
static void beacons(uint8_t pages, uint8_t active, unsigned long now) {
  if (pages < 2) return;
  int16_t x = (DISP_W - (pages * 10 - 4)) / 2;
  for (uint8_t p = 0; p < pages; p++, x += 10) {
    uint16_t c = p == active ? STAR : HULL_DK;
    for (uint8_t i = p * T->perPage; i < sessionCount && i < (p + 1) * T->perPage; i++) {
      if (p != active && isAlerting(sessions[i]) && (now / 300) % 2) c = stateColor(sessions[i].mood);
    }
    canvas.fillRect(x - 1, BEACON_Y - 1, 8, 8, INK);
    canvas.fillRect(x, BEACON_Y, 6, 6, c);
  }
}

// ── Hooks ───────────────────────────────────────────────────────

static int16_t orbitStep() { return ORBIT / pageCount(); }

static void page(uint8_t first, uint8_t count, int16_t ox, int16_t, unsigned long now) {
  OX = 0;
  backdrop(first / T->perPage * orbitStep() % ORBIT, nightOf(first, count), now);
  OX = ox;
  station(first, count, now);
  OX = 0;
  beacons(pageCount(), first / T->perPage, now);
}

// The station moves along its orbit: Earth and the stars slide, the modules swing out to the left and
// the next page's come in from the right. Always forwards, so the last page leads back to the first.
static void transition(uint8_t from, uint8_t to, uint16_t progress, int16_t, unsigned long now) {
  int32_t p = progress, e = p < 128 ? 2 * p * p / 256 : 256 - 2 * (256 - p) * (256 - p) / 256;   // ease in-out
  uint8_t pages = pageCount(), ahead = (to + pages - from) % pages;
  int16_t step = orbitStep(), shift = DISP_W * e / 256;
  uint8_t nFrom = onPage(from), nTo = onPage(to);
  OX = 0;
  backdrop((from * step + ahead * step * e / 256) % ORBIT,
           e < 128 ? nightOf(from * T->perPage, nFrom) : nightOf(to * T->perPage, nTo), now);
  OX = -shift;
  station(from * T->perPage, nFrom, now);
  OX = DISP_W - shift;
  station(to * T->perPage, nTo, now);
  OX = 0;
  beacons(pages, to, now);
}

static int16_t noPager(uint8_t) { return 0; }

// Nobody connected: an empty docking port on the truss, its guide lights chasing round, and a supply
// capsule hovering on its approach
static void emptyPort(unsigned long now) {
  OX = 0;
  backdrop(0, 0, now);
  truss();
  wing(4, 62, 30, 32);
  wing(40, 62, 30, 32);
  wing(170, 62, 30, 32);
  wing(206, 62, 30, 32);
  const int16_t cx = 120, cy = 101;
  disc(cx, cy, 25, INK);
  band(cx, cy, 24, 17, HULL);
  band(cx, cy, 17, 16, INK);
  disc(cx, cy, 15, NIGHT);
  for (int16_t d = -12; d <= 12; d += 3) {                 // the target cross, dashed
    rect(cx + d, cy, 2, 1, HULL_DK);
    rect(cx, cy + d, 1, 2, HULL_DK);
  }
  uint8_t lit = (now / 300) % 4;
  for (uint8_t i = 0; i < 4; i++) {
    int16_t lx = cx + BOLT[i * 2][0] * 20 / 100, ly = cy + BOLT[i * 2][1] * 20 / 100;
    rect(lx - 2, ly - 2, 5, 5, INK);
    rect(lx - 1, ly - 1, 3, 3, i == lit ? GREEN : HULL_DK);
  }
  // The capsule: a hull with a dark window and a blinking light, nosing in and backing off
  int16_t d = tri(now, 3600, 18), x = 186 - d, y = 30 + d / 2;
  rect(x - 1, y - 1, 22, 12, INK);
  rect(x, y, 20, 10, HULL);
  rect(x - 4, y + 3, 4, 4, HULL_DK);                       // its docking nose
  rect(x + 13, y + 3, 4, 4, NIGHT);
  rect(x + 20, y + 2, 3, 6, HULL_DK);
  if ((now / 600) % 2 == 0) rect(x + 8, y - 3, 2, 2, GREEN);
  // The plate
  const char* msg = "等待对接";
  int16_t tw = labelFont.getUTF8Width(msg), w = tw + 20, px = (DISP_W - w) / 2, py = 140;
  rect(cx - 2, cy + 25, 4, py - cy - 25, HULL_DK);
  rect(px - 1, py - 1, w + 2, 17, INK);
  rect(px, py, w, 15, STAR);
  labelFont.setForegroundColor(INK);
  labelFont.drawUTF8(px + 10, py + 12, msg);
}

// The settings notice: a dark comms panel with a blue frame across the upper middle; items wrap at gaps
static void notice(const char* text, unsigned long now) {
  char lines[3][64];
  uint8_t count = 0;
  const int16_t maxW = 184;
  const char* p = text;
  lines[0][0] = 0;
  while (*p && count < 3) {
    const char* gap = strstr(p, "  ");
    size_t len = gap ? (size_t)(gap - p) : strlen(p);
    char item[64], joined[64];
    snprintf(item, sizeof(item), "%.*s", (int)len, p);
    snprintf(joined, sizeof(joined), "%s%s%s", lines[count], lines[count][0] ? "  " : "", item);
    if (!lines[count][0] || labelFont.getUTF8Width(joined) <= maxW) {
      snprintf(lines[count], sizeof(lines[count]), "%s", joined);
    } else if (count < 2) {
      snprintf(lines[++count], sizeof(lines[count]), "%s", item);
    }
    p += len;
    while (*p == ' ') p++;
  }
  if (lines[count][0]) count++;
  if (!count) return;
  const int16_t w = 204, x = (DISP_W - w) / 2, h = 15 * count + 13, y = 60;
  OX = 0;
  rect(x - 1, y - 1, w + 2, h + 2, INK);
  rect(x, y, w, h, NIGHT);
  rect(x + 2, y + 2, w - 4, 1, BLUE);
  rect(x + 2, y + h - 3, w - 4, 1, BLUE);
  rect(x + 2, y + 3, 1, h - 6, BLUE);
  rect(x + w - 3, y + 3, 1, h - 6, BLUE);
  rect(x + 5, y + 5, 3, 3, (now / 300) % 2 ? GREEN : HULL_DK);
  labelFont.setForegroundColor(STAR);
  for (uint8_t l = 0; l < count; l++) {
    labelFont.drawUTF8((DISP_W - labelFont.getUTF8Width(lines[l])) / 2, y + 18 + 15 * l, lines[l]);
  }
}

const Theme THEME_ORBIT = {
  103, "orbit", "太空站", "每个会话是空间站上的一个舱段，绕着地球转", 0x64A8FF, 3, 4, 0,   // id key name tagline glow minFw perPage pageMs
  {
    SPACE, INK, AMBER, RED,                // bg gap waitFlash errorFrame
    INK, HULL_DK, STAR, BLUE, STAR,        // plate tileBorder text tag more
    SPACE, STAR, HULL_DK,                  // pagerBg pagerOn pagerOff
    HULL, NIGHT,                           // smoke sleepTarget: sleepers fade into the dark cabin
    NIGHT, STAR,                           // toastBg toastText
    {HULL, BLUE, SPARK, AMBER, GREEN, RED, HULL_DK},
    {PINK, MINT, VIOLET, PEACH, ORANGE, BLUE},
    {AMBER, RED, STAR, PINK, GREEN, BLUE},
  },
  SKINS, KNOT_LOGO,
  {ICON_GEAR_A, ICON_GEAR_B, ICON_HAMMER_A, ICON_HAMMER_B, ICON_ASK, ICON_CHECK, ICON_CROSS, ICON_ZZZ},
  {nullptr, nullptr, emptyPort, nullptr, page, transition, noPager, nullptr, notice, nullptr},
  // Squad and solo close over their scenes' 7200 and 6000 ms; the empty port's capsule takes 3600.
  {{0, 0, 0}, {0, 0, 0}, {0, 3600, 0}},
};

