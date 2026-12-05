// Theme greenhouse, 温室: a glass greenhouse. Wooden shelves hold rows of clay pots; every
// session is one pot with its creature sitting in the soil like part of the plant, and a wooden
// marker on a stake in the pot carries the agent tag and the title. States read from the plant and
// the pane behind it: leaves at rest, a blue gear bud, a watering can, wilted leaves and an amber "?"
// sign, a pink bloom shedding petals, red leaves with a beetle on the pot, a night pane with the moon.
// Subagents are seedlings in little pots beside it. The shelves change their arrangement with the
// count (one pot close up, one shelf of two, two shelves, three shelves); pages pan sideways along
// the shelf behind a sliding door frame, under a fixed roof whose seedlings mark the pages.
// Everything is a pure function of `now` and the session table, so there is no enter hook. Every
// animation that can show in the solo or squad previews divides 1200 ms, except those of thinking,
// error and sleeping (2400 ms at most), which only the 7200 ms squad preview shows.
#include "theme.h"

// Colours
#define GLASS    RGB(190, 222, 210)   // daylight through the panes
#define GLASS_HI RGB(224, 242, 234)   // glints, the roof
#define IRON     RGB(46, 84, 66)      // glazing bars, the watering can
#define WOOD     RGB(190, 136, 84)    // shelf planks
#define WOOD_DK  RGB(104, 64, 36)     // shelf aprons, the roof sign, agent tags
#define CLAY     RGB(172, 92, 60)
#define CLAY_DK  RGB(118, 58, 38)
#define SOIL     RGB(66, 42, 30)
#define LEAF     RGB(76, 168, 68)
#define LEAF_DK  RGB(36, 112, 52)
#define WILT     RGB(186, 156, 56)    // wilted and withered leaves
#define TAG      RGB(240, 226, 186)   // marker boards
#define INK      RGB(34, 30, 26)
#define AMBER    RGB(255, 176, 0)
#define RED      RGB(226, 56, 48)
#define BLUE     RGB(40, 104, 220)    // the thinking bud, water
#define PINK     RGB(240, 96, 150)    // the bloom
#define PINK_DK  RGB(196, 60, 116)    // the creases between its petals
#define NIGHT    RGB(30, 42, 82)      // a sleeper's pane
#define MOON     RGB(236, 232, 196)   // moon, stars, z; sleepers fade halfway to it
#define PANE_AMB RGB(252, 224, 150)   // a waiting pane
#define PANE_RED RGB(248, 184, 172)   // an erroring pane
#define ORANGE   RGB(230, 110, 24)
#define TEAL     RGB(20, 140, 130)
#define DS_BLUE  RGB(52, 92, 210)
#define CU_TOP   RGB(222, 226, 232)
#define CU_MID   RGB(140, 146, 158)
#define CU_DK    RGB(66, 72, 86)
#define VIOLET   RGB(140, 92, 214)

// Geometry
#define TOP      24          // the roof above never moves
#define CONTENT  (DISP_H - TOP)
#define BIG_U    6           // the close-up's creature unit

static const uint8_t ICON_GEAR_A[7]  = {0x08,0x5D,0x3E,0x77,0x3E,0x5D,0x08};
static const uint8_t ICON_GEAR_B[7]  = {0x22,0x1C,0x3E,0x36,0x3E,0x1C,0x22};
static const uint8_t ICON_KEYS_A[7]  = {0x00,0x7F,0x55,0x7F,0x6B,0x7F,0x00};
static const uint8_t ICON_KEYS_B[7]  = {0x00,0x7F,0x6B,0x7F,0x55,0x7F,0x00};
static const uint8_t ICON_ASK[7]     = {0x3E,0x63,0x03,0x0E,0x08,0x00,0x08};
static const uint8_t ICON_CHECK[7]   = {0x00,0x01,0x03,0x46,0x6C,0x38,0x10};
static const uint8_t ICON_CROSS[7]   = {0x63,0x77,0x3E,0x1C,0x3E,0x77,0x63};
static const uint8_t ICON_ZZZ[7]     = {0x7F,0x03,0x06,0x0C,0x18,0x30,0x7F};

// The cast on pale glass: dark outlines, cream faces, nothing in a leaf green
static const Skin SKINS[] = {
  {"CC", {".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB."},
   ORANGE, 0, 0, INK, 0, 11, 2, 8, 2, 3, 7, 2, EYES_SQUARE},
  {"CX", {"..BBBBBBBB..",      // cream buddy in a dark outline, the knot as a hat
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          "..BBBBBBBB.."},
   INK, 0, TAG, INK, 0, 11, 3, 7, 2, 3, 7, 2, EYES_SQUARE, true},
  {"OC", {".BBBBBBBBBB.",      // dark frame
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BBBBBBBBBB."},
   INK, 0, GLASS_HI, INK, 0, 11, 3, 7, 2, 3, 7, 2, EYES_SQUARE},
  {"PI", {"BBBBBBBBB...",      // pixel P whose counter is a single eye
          "BBBFFFFBB...",
          "BBBFFFFBB...",
          "BBBFFFFBB...",
          "BBBBBB...BBB",
          "BBBBBB...BBB",
          "BBB......BBB"},
   INK, 0, TAG, INK, -1, -1, 0, 9, 3, 4, -1, 1, EYES_SQUARE},
  {"DS", {"..........BB",      // whale in profile, tail up, pale belly
          "..BBBBB..BB.",
          ".BBBBBBB.BB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBB..",
          ".AAAAAAA....",
          "..AAAAAA...."},
   DS_BLUE, TAG, 0, TAG, 0, -1, 2, 6, 2, 2, -1, 2, EYES_SQUARE},
  {"WB", {".B........B.",      // teal cat with a night-blue mask
          ".BB......BB.",
          ".BBBBBBBBBB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BBBBBBBBBB."},
   TEAL, 0, NIGHT, TAG, 0, 11, 3, 7, 2, 3, 7, 3, EYES_SLASH},
  {"CU", {"....AAAA....",      // isometric cube: brightest top, mid left, dark right
          "..AAAAAAAA..",
          ".BAAAAAAAAF.",
          ".BBBAAAAFFF.",
          ".BBBBBFFFFF.",
          ".BBBBBFFFFF.",
          "...BBBFFF..."},
   CU_MID, CU_TOP, CU_DK, INK, 0, 11, 3, 7, 2, 3, 7, 4, EYES_SQUARE},
  {"QD", {"...AAAAA....",      // Qoder: white back, green speech bubble with its tail, a dark slit between
          "..AAAAAABB..",
          ".AAAAFBBBBB.",
          ".AAAFBBBBBB.",
          ".AAAFBBBBBB.",
          "..AAFBBBBBB.",
          "....ABBBB.B."},
   QD_GREEN, TAG, INK, INK, -1, -1, 5, 8, 2, 6, 9, 3, EYES_SQUARE},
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
// OX: x origin of the page being drawn; the pan draws two pages side by side.
static int16_t OX = 0;

static inline void rect(int16_t x, int16_t y, int16_t w, int16_t h, uint16_t c) {
  if (w > 0 && h > 0) canvas.fillRect(x + OX, y, w, h, c);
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

// 0..range..0 over one period
static int16_t lap(unsigned long t, unsigned long period, int16_t range) {
  unsigned long p = t % period, half = period / 2;
  return p < half ? (long)p * range / half : (long)(period - p) * range / half;
}

static Mood shown(const Session& s) { return s.mood == MOOD_UNKNOWN ? MOOD_IDLE : s.mood; }

// Pixel sprites: one char per cell, '.' is clear; L and D take the leaf colours given (so a state
// can recolour a plant), the rest are fixed. Runs of a colour are drawn as one rectangle. flip
// mirrors the sprite inside its own box.
static uint16_t inkOf(char ch, uint16_t l, uint16_t d) {
  switch (ch) {
    case 'L': return l;
    case 'D': return d;
    case 'W': return WILT;
    case 'P': return PINK;
    case 'A': return AMBER;
    case 'C': return TAG;
    case 'I': return INK;
    case 'M': return IRON;
    case 'O': return MOON;
    case 'B': return BLUE;
    case 'K': return PINK_DK;
    case 'R': return RED;
    case 'G': return GLASS_HI;
    default:  return INK;
  }
}

// h: a cell's size in half pixels, so the fine sprites below can be drawn at one and a half pixels a
// cell too (cells are then 1 and 2 pixels by turns)
static void sprite2(const char* const* rows, uint8_t n, int16_t x, int16_t y, uint8_t h, bool flip,
                    uint16_t l = LEAF, uint16_t d = LEAF_DK, uint8_t from = 0) {
  for (uint8_t r = from; r < n; r++) {
    const char* row = rows[r];
    int16_t w = strlen(row), top = r * h / 2;
    for (int16_t c = 0; c < w;) {
      char ch = row[c];
      if (ch == '.') { c++; continue; }
      int16_t e = c;
      while (e < w && row[e] == ch) e++;
      int16_t from = (flip ? w - e : c) * h / 2, to = (flip ? w - c : e) * h / 2;
      rect(x + from, y + top, to - from, (r + 1) * h / 2 - top, inkOf(ch, l, d));
      c = e;
    }
  }
}

static void sprite(const char* const* rows, uint8_t n, int16_t x, int16_t y, uint8_t k, bool flip,
                   uint16_t l = LEAF, uint16_t d = LEAF_DK, uint8_t from = 0) {
  sprite2(rows, n, x, y, 2 * k, flip, l, d, from);
}

// Leaves grow from their bottom-right cell; flipped they grow from the bottom-left
static const char* const LEAF_UP[4]    = {"LLL...", "LLLLD.", ".LLDD.", "...DDD"};
static const char* const LEAF_DROOP[4] = {"..DDDD", ".WWW.D", "WWW..D", "WW...D"};
static const char* const LEAF_FOLD[4]  = {"....D.", "...DD.", "...DD.", "....DD"};
static const char* const CAN[6]        = {".....MMMM.", "M....M..M.", ".M..MMMMMM", "..MMMMMMMM",
                                          "....MMMMMM", "....MMMMMM"};
static const char* const SPROUT[3]     = {"L.L", "LDL", ".D."};

// The same plant drawn fine: a pot's leaves and state props have three and two cells for each cell of
// the coarse sprites above, which stay for the leaves of the smallest pots (two pixels a cell, with
// nothing to divide), the seedlings and the empty house. Boxes and anchors are the coarse ones'.
static const char* const LEAF_UP_F[12] = {"...LLLLL..........", ".LLLLLLLLL........", "LLLLLLLLLLL.......",
                                          "LLDDLLLLLLLL......", "LLLLDDLLLLLLL.....", ".LLLLLDDLLLLLD....",
                                          ".LLLLLLLDDLLLD....", "..LLLLLLLLDDDD....", "...LLLLLLLLDDD....",
                                          ".....LLLDDDDDDD...", "..............DDD.", "...............DDD"};
static const char* const LEAF_DROOP_F[12] = {".......DDDDDDD....", ".....DDDWWW..DDD..", "....DDWWWWW....DD.",
                                             "...DWWWWWWW.....D.", "..WWWDWWWW......DD", ".WWWWDWWW........D",
                                             ".WWWWDWW.........D", "WWWWDWW..........D", "WWWWDW...........D",
                                             "WWWDW............D", ".WWW.............D",
                                             "..W..............D"};
static const char* const LEAF_FOLD_F[12] = {".............D....", "............DD....", "...........DDD....",
                                            "...........DDDD...", "..........DDDDD...", "..........DDDDD...",
                                            "..........DDDDD...", "...........DDDD...", "...........DDD....",
                                            "............DDD...", ".............DDD..", "..............DDD."};
static const char* const CAN_F[12] = {"...........MMMMMM...", "..........MM....MM..", "MM........M......M..",
                                      "MMM......MMMMMMMMMM.", ".MMM.....MMMMMMMMMMM", "..MMM...MMMMMMMMMM.M",
                                      "...MMM.MMMMMMMMMMM.M", "....MMMMMMMGGMMMMM.M", ".....MMMMMMGGMMMMMMM",
                                      "........MMMMMMMMMMM.", "........MMMMMMMMMM..", ".........MMMMMMMM..."};
static const char* const GEAR_F_A[14] = {"......BB......", "..B...BB...B..", ".BBBBBBBBBBBB.",
                                         "..BBBBBBBBBB..", "..BBBBBBBBBB..", "..BBBB..BBBB..",
                                         "BBBBB....BBBBB", "BBBBB....BBBBB", "..BBBB..BBBB..",
                                         "..BBBBBBBBBB..", "..BBBBBBBBBB..", ".BBBBBBBBBBBB.",
                                         "..B...BB...B..", "......BB......"};
static const char* const GEAR_F_B[14] = {"....BB..BB....", "...BBB..BBB...", "....BBBBBB....",
                                         ".B.BBBBBBBB.B.", "BBBBBBBBBBBBBB", "BBBBBB..BBBBBB",
                                         "..BBB....BBB..", "..BBB....BBB..", "BBBBBB..BBBBBB",
                                         "BBBBBBBBBBBBBB", ".B.BBBBBBBB.B.", "....BBBBBB....",
                                         "...BBB..BBB...", "....BB..BB...."};
static const char* const FLOWER_F[14] = {"....PPP..PPP..", "...PPPPPPPPPP.", ".PPKPPPPPPPKPP",
                                         "PPPPKPPPPPKPPP", "PPPPPKAAAKPPPP", "PPPPPAACAAPPP.",
                                         ".PPKKAAAAAKKPP", ".PPPPAAAAAPPPP", "PPPPPKAAAKPPPP",
                                         "PPPPKPPKPPKPPP", "PPPKPPPKPPPKPP", ".PPPPPPKPPPPP.",
                                         "..PPPPPPPPPP..", "...PPP..PPP..."};
static const char* const BUD_F[8] = {"..PP..", ".PPPP.", ".PPPP.", "PPPPPP", "PPPPPP", "DPPPPD", "DDPPDD",
                                     ".DDDD."};
static const char* const BEETLE_F_A[8] = {"...IIIIII...", ".IIICCIIIII.", "IIICIIIIIIRR", "IIIIIIIIIIRR",
                                          "IIIIIIIIIIII", ".IIIIIIIIII.", ".I..I..I..I.", "I..I..I..I.."};
static const char* const BEETLE_F_B[8] = {"...IIIIII...", ".IIICCIIIII.", "IIICIIIIIIRR", "IIIIIIIIIIRR",
                                          "IIIIIIIIIIII", ".IIIIIIIIII.", ".I..I..I..I.", "..I..I..I..I"};
static const char* const ASK_F[14] = {"....IIIIII....", "..IIIIIIIIII..", ".IIII....IIII.", ".III......III.",
                                      "..........III.", ".........IIII.", ".......IIIII..", "......IIII....",
                                      ".....III......", ".....III......", "..............", ".....III......",
                                      ".....III......", ".............."};

// A leaf in the box of a coarse one at k pixels a cell: fine when a cell divides in three
static void leaf(const char* const* coarse, const char* const* fine, int16_t x, int16_t y, uint8_t k, bool flip,
                 uint16_t l, uint16_t d, uint8_t from = 0) {
  if (k % 3) sprite(coarse, 4, x, y, k, flip, l, d, from);
  else sprite2(fine, 12, x, y, 2 * k / 3, flip, l, d, 3 * from);
}

// ── One pot ─────────────────────────────────────────────────────

struct Pot {
  const Session* s;         // null: an empty pot
  Mood m;
  bool alert, big;
  uint8_t u, su, fu;        // creature, prop and seedling units
  int16_t sx, sw, y0;       // the pane: x, width, top
  int16_t potBot;           // the plank's top; the pane ends here
  int16_t labelY, labelH;
  int16_t cx, top, feet;    // creature left, torso top, feet
  int16_t potX, potW, potTop;
  int16_t propX, sproutX;   // the column right of the creature for state props; seedlings after it
};

// A pane sx..sx+sw wide in a shelf tier y0..y0+h; the creature unit u
static Pot place(const Session* s, int16_t sx, int16_t sw, int16_t y0, int16_t h, uint8_t u, bool big) {
  Pot p = {};
  p.s = s;
  p.m = s ? shown(*s) : MOOD_IDLE;
  p.alert = s && isAlerting(*s);
  p.big = big;
  p.u = u;
  p.su = big ? 4 : (u + 2) / 2;
  p.fu = big ? 2 : 1;
  p.sx = sx;
  p.sw = sw;
  p.y0 = y0;
  p.labelH = big ? 15 : 13;
  p.labelY = y0 + h - p.labelH - 1;
  p.potBot = p.labelY - 3;
  p.potTop = p.potBot - (7 * u + 2);
  p.feet = p.m == MOOD_SLEEPING ? p.potTop + 1 : p.potTop + 2 * u;   // a sleeper lies on the soil
  p.top = p.feet - 9 * u;
  p.potW = 14 * u + 4;
  p.cx = sx + (big ? 30 : u >= 4 ? 16 : 3 * u + 10);
  p.potX = p.cx - u - 2;
  p.propX = p.cx + 12 * u + 2;
  p.sproutX = p.propX + (big ? 46 : u >= 4 ? 18 : 6 * u + 6);
  return p;
}

// The glass behind a pot: daylight, night for a sleeper, tinted amber or red for waiting and error,
// the tint blinking (300 ms) while the session is alerting
static void pane(const Pot& p, unsigned long now) {
  const int16_t h = p.potBot - p.y0;
  bool urgent = p.s && (p.m == MOOD_WAITING || p.m == MOOD_ERROR);
  uint16_t c = p.m == MOOD_SLEEPING ? NIGHT : !urgent ? GLASS : p.m == MOOD_WAITING ? PANE_AMB : PANE_RED;
  if (urgent && p.alert && (now / 300) % 2) c = GLASS;
  rect(p.sx, p.y0, p.sw, h, c);
  if (c == GLASS) {                                       // a glint in each light
    for (int16_t gx = p.sx + 8; gx < p.sx + p.sw; gx += 60) {
      for (uint8_t i = 0; i < 4; i++) rect(gx + 2 * i, p.y0 + 5 + 3 * i, 2, 3, GLASS_HI);
    }
  }
  for (int16_t bx = p.sx + 60; bx < p.sx + p.sw; bx += 60) rect(bx, p.y0, 1, h, IRON);   // glazing bars
  rect(p.sx, p.y0 + h * 2 / 5, p.sw, 1, IRON);
  rect(p.sx, p.y0, p.sw, 2, IRON);
  rect(p.sx, p.y0, 2, h, IRON);
  rect(p.sx + p.sw - 2, p.y0, 2, h, IRON);
  if (urgent) {                                           // the light's frame in the state colour
    uint16_t e = p.m == MOOD_WAITING ? AMBER : RED;
    rect(p.sx + 2, p.y0 + 2, p.sw - 4, 2, e);
    rect(p.sx + 2, p.y0 + h - 2, p.sw - 4, 2, e);
    rect(p.sx + 2, p.y0 + 2, 2, h - 2, e);
    rect(p.sx + p.sw - 4, p.y0 + 2, 2, h - 2, e);
    rect(p.sx + 4, p.y0 + 4, p.sw - 8, 1, WOOD_DK);      // a dark lip keeps the frame clear of pale glass
    rect(p.sx + 4, p.y0 + 4, 1, h - 6, WOOD_DK);
    rect(p.sx + p.sw - 5, p.y0 + 4, 1, h - 6, WOOD_DK);
  }
}

// A clay pot: a rim, its shadow, a body tapering a pixel each side every three rows
static void clayPot(int16_t x, int16_t top, int16_t w, int16_t bot, uint8_t u) {
  int16_t rimH = u + 1;
  rect(x, top, w, rimH, CLAY);
  rect(x, top + rimH, w, 1, CLAY_DK);
  int16_t inset = u / 2 + 1, shade = u / 2 + 1;
  for (int16_t y = top + rimH + 1; y < bot; y += 3, inset++) {
    int16_t hh = min<int16_t>(3, bot - y);
    rect(x + inset, y, w - 2 * inset, hh, CLAY);
    rect(x + w - inset - shade, y, shade, hh, CLAY_DK);
  }
}

static void soil(int16_t x, int16_t top, int16_t w, uint8_t u) {
  int16_t sh = max<int16_t>(u / 2, 1) + 1;
  rect(x + 2, top - sh, w - 4, sh, SOIL);
}

// The plant around the creature, by state
static void leaves(const Pot& p, unsigned long now) {
  const uint8_t u = p.u, k = p.big ? u : min<uint8_t>(u, 3), k2 = (u + 1) / 2;   // leaves stay in their pane
  const int16_t baseY = p.potTop + 1;
  int16_t lx = p.cx + u - 6 * k, rx = p.cx + 11 * u;
  switch (p.m) {
    case MOOD_WAITING:                                    // wilted, hanging over the rim
      leaf(LEAF_DROOP, LEAF_DROOP_F, lx, baseY - 4 * k, k, false, WILT, LEAF_DK);
      leaf(LEAF_DROOP, LEAF_DROOP_F, rx, baseY - 4 * k, k, true, WILT, LEAF_DK);
      return;
    case MOOD_SLEEPING:                                   // folded shut for the night
      leaf(LEAF_FOLD, LEAF_FOLD_F, lx, baseY - 4 * k, k, false, LEAF_DK, LEAF_DK);
      leaf(LEAF_FOLD, LEAF_FOLD_F, rx, baseY - 4 * k, k, true, LEAF_DK, LEAF_DK);
      return;
    default: break;
  }
  uint16_t l = LEAF, d = LEAF_DK;
  if (p.m == MOOD_ERROR) { l = RED; d = WILT; }           // reddened, withered at the stem
  int16_t sway = p.m == MOOD_IDLE ? (now / 600) % 2 : 0;
  leaf(LEAF_UP, LEAF_UP_F, lx, baseY - 4 * k, k, false, l, d);
  leaf(LEAF_UP, LEAF_UP_F, rx, baseY - 4 * k, k, true, l, d);
  // A higher leaf behind the creature's left side
  leaf(LEAF_UP, LEAF_UP_F, p.cx + u - 6 * k2, p.top + 5 * u - 4 * k2 - sway, k2, false, l, d);
  if (p.m == MOOD_WORKING) {                              // a new one unfurling on the right, 1200 ms
    uint8_t step = (now / 400) % 3;
    leaf(LEAF_UP, LEAF_UP_F, p.cx + 11 * u, p.top + 5 * u - 4 * k2, k2, true, l, d, 2 - step);
  }
}

// Working: a watering can over the right shoulder, three drops falling, 600 ms
static void wateringCan(const Pot& p, unsigned long now) {
  const uint8_t k = p.su;
  int16_t x = p.propX - 2 * k, y = p.top - 6 * k - p.u + (now / 300) % 2;
  sprite2(CAN_F, 12, x, y, k, false);
  int16_t tipY = y + 2 * k, fall = p.potTop - 3 * p.u - tipY;
  for (uint8_t i = 0; i < 3; i++) {
    unsigned long t = (now + i * 200) % 600;
    rect(x - (1 + 2 * i) * k, tipY + t * fall / 600, max<int16_t>(k / 2, 2), 2 * k - k / 2, BLUE);
  }
}

// Thinking: a bud on a stem whose head is a turning blue gear
static void gearBud(const Pot& p, unsigned long now) {
  const uint8_t k = p.su;
  int16_t gx = p.propX + 1, gy = p.top - 7 * k / 2 - (now / 600) % 2;
  int16_t stemW = max<int16_t>(k / 2, 2), stemX = gx + (7 * k - stemW) / 2;
  rect(stemX, gy + 7 * k, stemW, p.potTop - gy - 7 * k + 1, LEAF_DK);
  rect(stemX - 2 * k, gy + 7 * k, 4 * k + stemW, stemW, LEAF_DK);   // sepals
  rect(stemX - k, gy + 7 * k + stemW, 2 * k + stemW, stemW, LEAF_DK);
  sprite2((now / 300) % 2 ? GEAR_F_A : GEAR_F_B, 14, gx, gy, k, false);
}

// Waiting: an amber "?" sign on a stake in the soil; it wobbles while alerting
static void askSign(const Pot& p, unsigned long now) {
  const uint8_t k = p.su;
  int16_t s = 9 * k, x = p.propX + 1, y = p.top - s / 2 + (p.alert ? (now / 300) % 2 : 0);
  rect(x + s / 2 - k / 2, y + s, max<int16_t>(k, 2), p.potTop - y - s + 1, WOOD_DK);
  rect(x - 1, y - 1, s + 2, s + 2, INK);
  rect(x, y, s, s, AMBER);
  sprite2(ASK_F, 14, x + k, y + k, k, false);
}

// Done: the bud opens into a pink flower (400 ms) and petals drift down the pane, 1800 ms
static void bloom(const Pot& p, unsigned long now) {
  const uint8_t k = p.su;
  int16_t fx = p.propX + 1, fy = p.top - 7 * k / 2;
  int16_t stemW = max<int16_t>(k / 2, 2);
  rect(fx + (7 * k - stemW) / 2, fy + 7 * k, stemW, p.potTop - fy - 7 * k + 1, LEAF_DK);
  unsigned long t = now - p.s->moodSinceMs;
  if (t < 400) {
    sprite2(BUD_F, 8, fx + 2 * k, fy + 3 * k, k, false);
    return;
  }
  sprite2(FLOWER_F, 14, fx, fy, k, false);
  int16_t ps = k / 2 + 1;
  for (uint8_t i = 0; i < 4; i++) {
    unsigned long pt = (now + i * 450) % 1800;
    int16_t x = fx + 3 * k - (int32_t)pt * (8 * k + 6 * i) / 1800;
    int16_t y = fy + 6 * k + (int32_t)pt * (p.potBot - fy - 6 * k - 4) / 1800;
    rect(x + ((pt / 300) % 2) * k, y, ps, ps - 1 + (i % 2), i % 2 ? PINK : TAG);
  }
}

// Error: a beetle walking the pot's face, 2400 ms a lap
static void beetle(const Pot& p, unsigned long now) {
  const uint8_t k = p.su;
  int16_t range = p.potW - 8 - 6 * k;
  int16_t x = p.potX + 4 + lap(now, 2400, range), y = p.potTop + p.u + 3;
  bool right = now % 2400 < 1200;
  sprite2((now / 150) % 2 ? BEETLE_F_A : BEETLE_F_B, 8, x, y, k, !right);   // its red eye towards where it walks
}

// Sleeping: a moon in the pane's corner, stars twinkling (1200 ms), z rising (2400 ms)
static void night(const Pot& p, unsigned long now) {
  const uint8_t k = p.su;
  int16_t r = 2 + 2 * k, mx = p.sx + p.sw - 8 - r, my = p.y0 + 6 + r;
  canvas.fillCircle(mx + OX, my, r, MOON);
  canvas.fillCircle(mx + OX + r / 2 + 1, my - r / 3 - 1, r, NIGHT);
  static const int8_t STAR[3][2] = {{-34, 4}, {-20, 16}, {-48, 12}};
  for (uint8_t i = 0; i < 3; i++) {
    if ((now / 400 + i) % 3 == 0) continue;
    rect(mx + STAR[i][0] * k / 2, p.y0 + STAR[i][1] * k / 2 + 4, 1 + k / 3, 1 + k / 3, MOON);
  }
}

static void zzz(const Pot& p, unsigned long now) {
  uint8_t size = p.big ? 2 : 1;
  int16_t rise = 8 * p.u;
  for (uint8_t i = 0; i < 3; i++) {
    unsigned long t = (now + i * 800) % 2400;
    int16_t x = p.cx + 10 * p.u + i * 3 * size + t * 4 / 2400;
    int16_t y = p.feet - 4 * p.u - 8 * size - t * rise / 2400;
    if (y < p.y0 + 3) continue;
    text5x7("z", x, y, size, t < 1800 ? MOON : GLASS_HI);
  }
}

// Subagents: seedlings in little pots on the shelf, "+N" when the shelf runs out
static void seedlings(const Pot& p, unsigned long now) {
  const Session& s = *p.s;
  uint8_t n = s.followerCount;
  if (!n) return;
  const uint8_t fu = p.fu;
  const int16_t pw = 12 * fu + 4, ph = 5 * fu + 1, pitch = pw + 1, badge = 14;
  int16_t room = p.sx + p.sw - 4 - p.sproutX;
  uint8_t fit = room >= pitch ? room / pitch : 0;
  uint8_t shown = n <= fit ? n : (room >= badge ? (room - badge) / pitch : 0);
  int16_t x = p.sproutX;
  for (uint8_t i = 0; i < shown; i++, x += pitch) {
    const Follower& f = s.followers[i];
    unsigned long age = now - f.bornMs;
    int16_t drop = age < 400 ? (400 - age) / 40 : 0;     // planted from above
    int16_t top = p.potBot - ph;
    sprite(SPROUT, 3, x - fu, top - 3 * fu, fu, false);   // two leaves beside it
    rect(x + 1, top - fu, pw - 2, fu, SOIL);
    drawCreature(s.src, s.color, f.mood, f.moodSinceMs, false, x + 2 + OX, top + fu + 1 - drop, fu, now + i * 110);
    rect(x, top, pw, fu + 1, CLAY);
    rect(x + fu, top + fu + 1, pw - 2 * fu, ph - fu - 1, CLAY);
    rect(x + pw - 2 * fu, top + fu + 1, fu, ph - fu - 1, CLAY_DK);
    if (f.mood == MOOD_WAITING && !(p.alert && (now / 300) % 2)) {   // its own little "?" tag
      int16_t qy = top - 9 * fu - 13 * fu;
      rect(x + pw / 2 - 5 * fu, qy, 10 * fu, 10 * fu, INK);
      rect(x + pw / 2 - 4 * fu, qy + fu, 8 * fu, 8 * fu, AMBER);
      glyph(x + pw / 2 - 3 * fu, qy + 2 * fu, ICON_ASK, fu, INK);
    }
  }
  if (shown < n) {
    char more[5];
    snprintf(more, sizeof(more), "+%u", n - shown);
    text5x7(more, x + 1, p.potBot - 9, 1, INK);
  }
}

// ── The marker ──────────────────────────────────────────────────
static const char* const STATE_WORD[7] = {"空闲", "思考中", "工作中", "等你批准", "完成", "出错", "睡着了"};

static void marker(const Pot& p, unsigned long now) {
  const Session& s = *p.s;
  bool waiting = p.m == MOOD_WAITING;
  uint16_t bg = waiting && !(p.alert && (now / 300) % 2) ? AMBER : TAG;
  const int16_t maxW = p.sw - 8, x = p.sx + 4, y = p.labelY, h = p.labelH, base = y + h - 3;
  int16_t tagW = s.src[0] ? 14 : 0;
  int16_t wordW = p.big ? labelFont.getUTF8Width(STATE_WORD[p.m]) + 8 : 0;
  char label[sizeof(Session::title)];
  int16_t lw = fitLabel(label, sizeof(label), labelOf(s), maxW - 7 - tagW - wordW);
  int16_t w = p.big ? maxW : 7 + tagW + lw;
  // The stake: from the marker up into the pot
  int16_t stX = p.potX + 2 * p.u, stW = max<int16_t>(2, p.u / 2 + 1);
  rect(stX, p.potTop + p.u + 2, stW, y - p.potTop - p.u - 2, TAG);
  rect(stX + stW, p.potTop + p.u + 2, 1, y - p.potTop - p.u - 2, WOOD_DK);
  rect(x, y, w, h, bg);
  if (p.m == MOOD_ERROR) rect(x, y, 3, h, RED);
  int16_t tx = x + 4;
  if (s.src[0]) {
    text5x7(s.src, tx, y + (h - 7) / 2, 1, p.m == MOOD_ERROR ? RED : WOOD_DK);
    tx += tagW;
  }
  drawLabel(label, tx + OX, base, lw, INK);
  if (p.big) {
    labelFont.setForegroundColor(waiting ? INK : WOOD_DK);
    labelFont.drawUTF8(x + w - wordW + 4 + OX, base, STATE_WORD[p.m]);
  }
}

// Everything of a pot in front of its pane
static void plant(const Pot& p, unsigned long now) {
  if (!p.s) {                                             // an empty pot waiting for seeds
    soil(p.potX, p.potTop, p.potW, p.u);
    clayPot(p.potX, p.potTop, p.potW, p.potBot, p.u);
    return;
  }
  const Session& s = *p.s;
  if (p.m == MOOD_SLEEPING) night(p, now);
  leaves(p, now);
  soil(p.potX, p.potTop, p.potW, p.u);
  drawCreature(s.src, s.color, p.m, s.moodSinceMs, false, p.cx + OX, p.feet, p.u, now);
  clayPot(p.potX, p.potTop, p.potW, p.potBot, p.u);
  switch (p.m) {
    case MOOD_THINKING: gearBud(p, now); break;
    case MOOD_WORKING:  wateringCan(p, now); break;
    case MOOD_WAITING:  askSign(p, now); break;
    case MOOD_DONE:     bloom(p, now); break;
    case MOOD_ERROR:    beetle(p, now); break;
    case MOOD_SLEEPING: zzz(p, now); break;
    default: break;
  }
  seedlings(p, now);
  marker(p, now);
}

// ── The house ───────────────────────────────────────────────────

// A shelf under a tier: the plank the pots stand on, the apron the markers hang on
static void shelf(int16_t y0, int16_t h, bool big) {
  int16_t labelH = big ? 15 : 13, labelY = y0 + h - labelH - 1;
  rect(0, labelY - 3, DISP_W, 3, WOOD);
  rect(0, labelY, DISP_W, labelH + 1, WOOD_DK);
}

// Vines hanging from the roof beam where a layout leaves the upper glass empty, swaying 1200 ms
static void vines(const int16_t* xs, const int16_t* lens, uint8_t n, unsigned long now) {
  for (uint8_t v = 0; v < n; v++) {
    for (int16_t y = TOP; y < TOP + lens[v]; y += 2) {
      int16_t d = y - TOP, sway = ((now / 600 + v) % 2) * (d > lens[v] / 2 ? 1 : 0);
      rect(xs[v] + sway, y, 1, 2, LEAF_DK);
      if (d % 8 == 4) {
        bool right = (d / 8 + v) % 2;
        rect(right ? xs[v] + sway + 1 : xs[v] + sway - 3, y, 3, 2, LEAF);
      }
    }
  }
}

static void layoutOf(uint8_t count, uint8_t& tiers, uint8_t& u) {
  tiers = count <= 2 ? 1 : count <= 4 ? 2 : 3;
  u = tiers == 1 ? 4 : tiers == 2 ? 3 : 2;
}

// Pots first..first+count-1; a tier's second place is an empty pot when the count is odd
static void shelves(uint8_t first, uint8_t count, unsigned long now) {
  if (count == 1) {
    static const int16_t XS[3] = {12, 176, 216}, LENS[3] = {64, 90, 52};
    Pot p = place(&sessions[first], 0, DISP_W, TOP, CONTENT, BIG_U, true);
    pane(p, now);
    shelf(TOP, CONTENT, true);
    vines(XS, LENS, 3, now);
    plant(p, now);
    return;
  }
  uint8_t tiers, u;
  layoutOf(count, tiers, u);
  const int16_t h = CONTENT / tiers;
  for (uint8_t t = 0; t < tiers; t++) {
    int16_t y0 = TOP + t * h;
    shelf(y0, h, false);
    for (uint8_t j = 0; j < 2; j++) {
      uint8_t i = t * 2 + j;
      Pot p = place(i < count ? &sessions[first + i] : nullptr, j * 120, 120, y0, h, u, false);
      pane(p, now);
      plant(p, now);
    }
  }
  if (tiers == 1) {
    static const int16_t XS[3] = {40, 112, 214}, LENS[3] = {70, 44, 80};
    vines(XS, LENS, 3, now);
  } else if (tiers == 2) {
    static const int16_t XS[3] = {8, 104, 230}, LENS[3] = {28, 18, 36};
    vines(XS, LENS, 3, now);
  }
}

static uint8_t onPage(uint8_t p) {
  uint8_t first = p * T->perPage;
  return sessionCount > first ? min<uint8_t>(sessionCount - first, T->perPage) : 0;
}

// The roof: glazing on rafters, the beam, a wooden sign with the pot count, seedlings for pages on the
// right (the page shown has sprouted; another page's seed blinks in an alerting session's colour)
static void roof(bool count, uint8_t active, unsigned long now) {
  rect(0, 0, DISP_W, TOP - 4, GLASS_HI);
  rect(0, 9, DISP_W, 1, IRON);
  for (int16_t x = 18; x < DISP_W + 10; x += 30) canvas.drawLine(x, 0, x - 8, TOP - 5, IRON);
  rect(0, TOP - 4, DISP_W, 4, IRON);
  rect(0, TOP - 4, DISP_W, 1, LEAF_DK);
  // The sign
  char digits[4] = "";
  if (count) snprintf(digits, sizeof(digits), "%u", sessionCount);
  int16_t nameW = labelFont.getUTF8Width("温室"), potW = labelFont.getUTF8Width("盆");
  int16_t dw = count ? 6 * strlen(digits) - 1 : 0;
  int16_t w = 8 + nameW + (count ? 6 + dw + 2 + potW : 0) + 6, x = 6, y = 2, h = 17;
  rect(x, y, w, h, WOOD);
  rect(x + 1, y + 1, w - 2, h - 2, WOOD_DK);
  labelFont.setForegroundColor(TAG);
  labelFont.drawUTF8(x + 8, y + 13, "温室");
  if (count) {
    int16_t cx = x + 8 + nameW + 6;
    rect(cx - 3, y + 4, 1, h - 8, WOOD);
    text5x7(digits, cx + 1, y + 5, 1, AMBER);
    labelFont.setForegroundColor(TAG);
    labelFont.drawUTF8(cx + dw + 3, y + 13, "盆");
  }
  uint8_t pages = pageCount();
  if (!count || pages < 2) return;
  int16_t px = DISP_W - 6 - pages * 11;
  for (uint8_t p = 0; p < pages; p++, px += 11) {
    if (p == active) {
      sprite(SPROUT, 3, px + 1, 6, 2, false);
      rect(px + 3, 12, 2, 6, LEAF_DK);
      continue;
    }
    uint16_t c = WOOD_DK;
    for (uint8_t i = p * T->perPage; i < sessionCount && i < (p + 1) * T->perPage; i++) {
      if (isAlerting(sessions[i]) && (now / 250) % 2) c = stateColor(sessions[i].mood);
    }
    rect(px + 1, 12, 6, 5, c == WOOD_DK ? WOOD : c);
    rect(px + 2, 11, 4, 7, c);
  }
}

// ── Hooks ───────────────────────────────────────────────────────

static void page(uint8_t first, uint8_t count, int16_t ox, int16_t, unsigned long now) {
  OX = ox;
  shelves(first, count, now);
  OX = 0;
  roof(true, first / T->perPage, now);
}

// The camera pans along the shelves; the edge between the two pages is a sliding door's frame
static void transition(uint8_t from, uint8_t to, uint16_t progress, int16_t, unsigned long now) {
  int32_t p = progress, e = p < 128 ? 2 * p * p / 256 : 256 - 2 * (256 - p) * (256 - p) / 256;   // ease in-out
  int8_t dir = to > from ? 1 : -1;                        // later pages lie to the right
  int16_t off = DISP_W * e / 256;
  OX = -dir * off;
  shelves(from * T->perPage, onPage(from), now);
  OX = dir * (DISP_W - off);
  shelves(to * T->perPage, onPage(to), now);
  OX = 0;
  int16_t seam = dir > 0 ? DISP_W - off : off;
  rect(seam - 3, TOP, 6, CONTENT, IRON);
  rect(seam - 1, TOP, 1, CONTENT, GLASS_HI);
  rect(seam - 3, TOP + CONTENT / 2 - 8, 6, 16, WOOD_DK);   // the door's handle
  roof(true, to, now);
}

static int16_t noPager(uint8_t) { return 0; }

// Nobody connected: empty pots on bare shelves, a sign 等待播种, a butterfly looking around (6000 ms)
static void emptyHouse(unsigned long now) {
  OX = 0;
  const int16_t h = CONTENT / 3;
  for (uint8_t t = 0; t < 3; t++) {
    int16_t y0 = TOP + t * h;
    shelf(y0, h, false);
    for (uint8_t j = 0; j < 2; j++) {
      Pot p = place(nullptr, j * 120, 120, y0, h, 2, false);
      pane(p, now);
      plant(p, now);
    }
  }
  // The sign stands on the middle shelf between the pots
  const char* msg = "等待播种";
  int16_t tw = labelFont.getUTF8Width(msg), w = tw + 14, sh = 20, x = (DISP_W - w) / 2, y = TOP + h + 14;
  int16_t plank = TOP + 2 * h - 17;
  rect(x + 8, y + sh, 3, plank - y - sh, WOOD_DK);
  rect(x + w - 11, y + sh, 3, plank - y - sh, WOOD_DK);
  rect(x, y, w, sh, WOOD_DK);
  rect(x + 2, y + 2, w - 4, sh - 4, TAG);
  labelFont.setForegroundColor(INK);
  labelFont.drawUTF8(x + 7, y + 15, msg);
  // A watering can resting on the top shelf
  sprite(CAN, 6, 92, TOP + h - 17 - 12, 2, false);
  // The butterfly, wandering the top tier
  static const char* const OPEN[4] = {"PP.PP", "PPIPP", ".AIA.", ".A.A."};
  static const char* const SHUT[4] = {".PIP.", ".PIP.", "..I..", "..I.."};
  int16_t bx = 30 + lap(now, 6000, 170), by = TOP + 14 + lap(now + 1500, 3000, 24);
  sprite((now / 300) % 2 ? OPEN : SHUT, 4, bx, by, 2, false);
  roof(false, 0, now);
}

// The settings notice: a marker board hanging from the roof beam; items wrap at their gaps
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
      strlcpy(lines[count], joined, sizeof(lines[count]));
    } else if (count < 2) {
      strlcpy(lines[++count], item, sizeof(lines[count]));
    }
    p += len;
    while (*p == ' ') p++;
  }
  if (lines[count][0]) count++;
  if (!count) return;
  const int16_t w = 200, x = (DISP_W - w) / 2, y = TOP + 8;
  int16_t h = 14 * count + 12;
  // A board ending inside a marker band would leave half a marker peeking out: cover the band
  uint8_t n = onPage(slideTo >= 0 ? (uint8_t)slideTo : currentPage);
  if (n >= 2) {
    uint8_t tiers, u;
    layoutOf(n, tiers, u);
    const int16_t th = CONTENT / tiers;
    for (uint8_t t = 1; t <= tiers; t++) {
      int16_t bandTop = TOP + t * th - 17, bandEnd = TOP + t * th;
      if (y + h > bandTop && y + h < bandEnd) h = bandEnd - y;
    }
  }
  rect(x + 24, TOP, 2, y - TOP, WOOD_DK);                 // the cords it hangs from
  rect(x + w - 26, TOP, 2, y - TOP, WOOD_DK);
  rect(x + 2, y + 2, w, h, IRON);                         // shadow
  rect(x, y, w, h, WOOD_DK);
  rect(x + 2, y + 2, w - 4, h - 4, TAG);
  rect(x + 2, y + 2, w - 4, 2, LEAF);
  labelFont.setForegroundColor(INK);
  for (uint8_t l = 0; l < count; l++) {
    labelFont.drawUTF8((DISP_W - labelFont.getUTF8Width(lines[l])) / 2, y + 17 + 14 * l, lines[l]);
  }
  (void)now;
}

const Theme THEME_GREENHOUSE = {
  102, "greenhouse", "温室", "花架上的每一盆植物都是一个会话", 0x4CA844, 3, 6, 0,   // id key name tagline glow minFw perPage pageMs
  {
    GLASS, IRON, AMBER, RED,                // bg gap waitFlash errorFrame
    TAG, IRON, INK, WOOD_DK, INK,           // plate tileBorder text tag more
    GLASS_HI, LEAF, WOOD_DK,                // pagerBg pagerOn pagerOff
    WOOD_DK, MOON,                          // smoke sleepTarget: sleepers turn moonlit
    TAG, INK,                               // toastBg toastText
    {LEAF_DK, BLUE, LEAF, AMBER, PINK, RED, NIGHT},
    {VIOLET, PINK, TEAL, CU_MID, WOOD_DK, DS_BLUE},
    {PINK, TAG, AMBER, BLUE, PINK, TAG},
  },
  SKINS, KNOT_LOGO,
  {ICON_GEAR_A, ICON_GEAR_B, ICON_KEYS_A, ICON_KEYS_B, ICON_ASK, ICON_CHECK, ICON_CROSS, ICON_ZZZ},
  {nullptr, nullptr, emptyHouse, nullptr, page, transition, noPager, nullptr, notice, nullptr},
  {{0, 0, 0}, {0, 0, 0}, {0, 0, 0}},
};

