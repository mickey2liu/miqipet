// Theme departures, 航班屏: an airport split-flap departures board. Every session is a
// flight: its agent stands at the gate at the head of the row, the agent tag plus three digits is
// the flight number on flap tiles, the title is the destination, and the status cell on the right
// says the state in airline words: 候机 / 值机中 / 登机中 / 请到柜台 / 已起飞 / 延误 / 过夜.
// Six rows a page; empty rows are blank flaps. A status that changes flips over like a split-flap
// (blank, a blur, then the new word), and a page change flips every row over, top row first.
// One session is a gate display close-up; nobody connected reads 暂无航班.
//
// Flips are drawn by snapshotting the old picture of a band of rows (SNAP) and folding the new one
// over it, row by row. The big words of the close-up are drawn at 1x into the top rows before the
// background, read back as a mask and drawn 2x. Both are scratch for one frame (Scratch, 24 KB, which
// the board lends only while this theme is drawing): everything is a pure function of `now` and the
// session table, so there is no enter hook. Periods divide 1200 ms except
// the empty board's 1500 ms flap cascade and 1000 ms beacon, so squad closes in 7200 and the
// close-up and the empty board in 6000. A squad frame stays at 16 colours (4-bit preview sheet).
#include "theme.h"

// Colours. The board takes thirteen; the agents and their sleeping shades add the rest.
#define BASE     RGB(11, 15, 21)      // the board
#define ROWBG    RGB(19, 25, 34)      // a row's panel
#define FLAP     RGB(32, 40, 52)      // a flap tile
#define FLAP_HI  RGB(58, 70, 88)      // a flap catching the light while it turns
#define SPLIT    RGB(5, 8, 12)        // the split through every flap; ink on solid cells
#define AMBER    RGB(245, 166, 35)
#define AMBER_DK RGB(160, 110, 26)    // column heads, flight count, directory names
#define WHITE    RGB(232, 236, 240)
#define GREEN    RGB(16, 185, 129)
#define CYAN     RGB(56, 189, 248)
#define RED      RGB(204, 40, 40)
#define RED_LT   RGB(255, 100, 100)   // red words on a dark flap
#define GREY     RGB(90, 104, 122)
#define WAIT_BG  RGB(66, 44, 6)       // a waiting row's panel
#define ERR_BG   RGB(56, 16, 20)      // an erroring row's panel
#define ORANGE   RGB(240, 128, 72)
#define BLUE     RGB(84, 122, 255)
#define TEAL     RGB(20, 214, 176)
#define VIOLET   RGB(176, 146, 255)
#define SLATE    RGB(146, 156, 176)
#define INK      SPLIT

// Geometry
#define HEAD_H   22                   // plane, 出发, flight count, page squares
#define ROWS_Y   36                   // column heads in [HEAD_H, ROWS_Y)
#define ROW_H    34
#define ROWS     6
#define GATE_X   3                    // the agent, u = 2
#define FOLLOW_X 29                   // its first subagent, u = 1, and +N above it
#define CODE_X   45                   // flight number: 5 tiles, a gap after the tag
#define DEST_X   95
#define DEST_R   176
#define CHIP_X   180                  // status cell
#define CHIP_W   58
#define FLIP_MS  300UL                // one flap turning; a status change turns two
#define SNAP_ROWS 40
#define MASK_W   120                  // 1x words for the close-up: 10 Chinese characters
#define MASK_H   14

static const uint8_t I_GEAR_A[7]  = {0x08,0x49,0x2A,0x63,0x2A,0x49,0x08};
static const uint8_t I_GEAR_B[7]  = {0x22,0x14,0x22,0x41,0x22,0x14,0x22};
static const uint8_t I_KEYS_A[7]  = {0x00,0x55,0x00,0x2A,0x00,0x7F,0x00};
static const uint8_t I_KEYS_B[7]  = {0x00,0x2A,0x00,0x55,0x00,0x7F,0x00};
static const uint8_t I_ASK[7]     = {0x1C,0x22,0x02,0x0C,0x08,0x00,0x08};
static const uint8_t I_CHECK[7]   = {0x00,0x01,0x02,0x44,0x28,0x10,0x00};
static const uint8_t I_CROSS[7]   = {0x41,0x22,0x14,0x08,0x14,0x22,0x41};
static const uint8_t I_ZZZ[7]     = {0x7C,0x08,0x10,0x20,0x7C,0x00,0x00};

// Bright agents for a dark board. CX is white with a dark face, OC a hollow light frame.
static const Skin SKINS[] = {
  {"CC", {".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBBB."},
   ORANGE, 0, 0, INK, 0, 11, 2, 8, 2, 3, 7, 2, EYES_SQUARE},
  {"CX", {"..BBBBBBBB..",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          "..BBBBBBBB.."},
   WHITE, 0, FLAP, CYAN, 0, 11, 3, 7, 2, 3, 7, 2, EYES_SQUARE, true},
  {"OC", {".BBBBBBBBBB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BBBBBBBBBB."},
   SLATE, 0, INK, WHITE, 0, 11, 3, 7, 2, 3, 7, 2, EYES_SQUARE},
  {"PI", {"BBBBBBBBB...",
          "BBBFFFFBB...",
          "BBBFFFFBB...",
          "BBBFFFFBB...",
          "BBBBBB...BBB",
          "BBBBBB...BBB",
          "BBB......BBB"},
   VIOLET, 0, INK, AMBER, -1, -1, 0, 9, 3, 4, -1, 1, EYES_SQUARE},
  {"DS", {"..........BB",
          "..BBBBB..BB.",
          ".BBBBBBB.BB.",
          ".BBBBBBBBBB.",
          ".BBBBBBBBB..",
          ".AAAAAAA....",
          "..AAAAAA...."},
   BLUE, WHITE, 0, WHITE, 0, -1, 2, 6, 2, 2, -1, 2, EYES_SQUARE},
  {"WB", {".B........B.",
          ".BB......BB.",
          ".BBBBBBBBBB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BFFFFFFFFB.",
          ".BBBBBBBBBB."},
   TEAL, 0, INK, TEAL, 0, 11, 3, 7, 2, 3, 7, 3, EYES_SLASH},
  {"CU", {"....AAAA....",      // isometric cube: white top, slate left, grey right
          "..AAAAAAAA..",
          ".BAAAAAAAAF.",
          ".BBBAAAAFFF.",
          ".BBBBBFFFFF.",
          ".BBBBBFFFFF.",
          "...BBBFFF..."},
   SLATE, WHITE, GREY, INK, 0, 11, 3, 7, 2, 3, 7, 4, EYES_SQUARE},
  {"QD", {"...AAAAA....",      // Qoder: white back, green speech bubble with its tail, a dark slit between
          "..AAAAAABB..",
          ".AAAAFBBBBB.",
          ".AAAFBBBBBB.",
          ".AAAFBBBBBB.",
          "..AAFBBBBBB.",
          "....ABBBB.B."},
   QD_GREEN, WHITE, INK, INK, -1, -1, 5, 8, 2, 6, 9, 3, EYES_SQUARE},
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

// ── Pixel art: 'X' is ink ───────────────────────────────────────

static const char* const PLANE_TOP[10] = {   // header: seen from above, nose up
  ".....X.....",
  "....XXX....",
  "....XXX....",
  "...XXXXX...",
  ".XXXXXXXXX.",
  "XXXXXXXXXXX",
  "....XXX....",
  "....XXX....",
  "...XXXXX...",
  "..XXXXXXX..",
};
static const char* const PLANE_UP[7] = {     // 已起飞: seen from above, nose right
  "....X....",
  "....XX...",
  "X...XXX..",
  "XXXXXXXXX",
  "X...XXX..",
  "....XX...",
  "....X....",
};
static const char* const ARROW[7] = {"X....", "XX...", ".XX..", "..XX.", ".XX..", "XX...", "X...."};
static const char* const ASK[7]   = {".XXX.", "X...X", "....X", "..XX.", "..X..", ".....", "..X.."};
static const char* const BANG[7]  = {"XX", "XX", "XX", "XX", "..", "XX", ".."};
static const char* const ZED[5]   = {"XXXX", "...X", "..X.", ".X..", "XXXX"};
static const char* const PARKED[8] = {       // the empty board's plane at its stand, side view, nose left
  "..................XX..",
  ".................XXX..",
  "..XXXXXXXXXXXXXXXXXX..",
  ".XXXXXXXXXXXXXXXXXXXXX",
  "XXXXXXXXXXXXXXXXXXXXX.",
  ".XXXXXXXXXXXXXXXXXXX..",
  "......XXXXXXX.........",
  "...X.........X........",
};

static void sprite(const char* const* rows, uint8_t n, int16_t x, int16_t y, uint8_t u, uint16_t c) {
  for (uint8_t r = 0; r < n; r++) {
    const char* row = rows[r];
    for (int16_t i = 0; row[i];) {
      if (row[i] != 'X') { i++; continue; }
      int16_t j = i;
      while (row[j] == 'X') j++;
      canvas.fillRect(x + i * u, y + r * u, (j - i) * u, u, c);
      i = j;
    }
  }
}

static int16_t spriteW(const char* const* rows) { return (int16_t)strlen(rows[0]); }

// ── Text ────────────────────────────────────────────────────────

static int16_t text(const char* s, int16_t x, int16_t baseline, uint16_t c) {
  labelFont.setForegroundColor(c);
  labelFont.drawUTF8(x, baseline, s);
  return labelFont.getUTF8Width(s);
}

static int16_t widthOf(const char* s) { return labelFont.getUTF8Width(s); }

static void small(const char* s, int16_t x, int16_t y, uint16_t c, uint8_t size = 1) {
  canvas.setTextSize(size);
  canvas.setTextColor(c);
  canvas.setCursor(x, y);
  canvas.print(s);
  canvas.setTextSize(1);
}

static bool blink(unsigned long now, unsigned long period) { return (now % period) < period / 2; }

// One frame's scratch. Every hook that flips or draws big words calls scratch() first. On the board
// it is themeScratch()'s block, and when there is no RAM for it S is null: flaps then change without
// turning and the big words are missing, nothing else.
struct Scratch {
  uint16_t snap[DISP_W * SNAP_ROWS];    // the old picture of a band of rows, full width
  uint8_t mask[3][MASK_H][MASK_W];      // words at 1x, one byte a pixel
};
#ifdef CLAWD_HOST
static Scratch HOST_SCRATCH;
static Scratch* S = &HOST_SCRATCH;
static void scratch() {}
#else
static Scratch* S;
static void scratch() { S = (Scratch*)themeScratch(sizeof(Scratch)); }
#endif

// Words at 2x. prepare() draws them at 1x into the top rows of the frame, which the caller paints
// over right after, and keeps their pixels; big() draws a kept word doubled.
static int16_t maskW[3];

static void prepare(uint8_t slot, const char* s, int16_t maxW = MASK_W) {
  char cut[sizeof(Session::title)];
  maskW[slot] = fitLabel(cut, sizeof(cut), s, maxW);
  if (!S) return;
  canvas.fillRect(0, 0, MASK_W, MASK_H, 0x0000);
  labelFont.setForegroundColor(0xFFFF);
  labelFont.drawUTF8(0, 11, cut);
  const uint16_t* buf = canvas.getBuffer();
  for (int16_t y = 0; y < MASK_H; y++) {
    for (int16_t x = 0; x < MASK_W; x++) S->mask[slot][y][x] = buf[y * DISP_W + x] == 0xFFFF;
  }
}

// Columns [from, to) of the kept word, column `from` at x
static void big(uint8_t slot, int16_t x, int16_t y, uint16_t c, int16_t from = 0, int16_t to = MASK_W) {
  if (!S) return;
  for (int16_t r = 0; r < MASK_H; r++) {
    const uint8_t* row = S->mask[slot][r];
    for (int16_t i = from; i < to;) {
      if (!row[i]) { i++; continue; }
      int16_t j = i;
      while (j < to && row[j]) j++;
      canvas.fillRect(x + 2 * (i - from), y + 2 * r, 2 * (j - i), 2, c);
      i = j;
    }
  }
}

// ── Flaps ───────────────────────────────────────────────────────

static void tile(int16_t x, int16_t y, int16_t w, int16_t h, uint16_t face) {
  canvas.fillRect(x, y, w, h, face);
  canvas.drawFastHLine(x, y + h / 2, w, SPLIT);
}

// Keeps the old picture of rows [y, y+h), full width
static void snap(int16_t y, int16_t h) {
  if (!S) return;
  const uint16_t* src = canvas.getBuffer() + y * DISP_W;
  for (int32_t i = 0; i < (int32_t)h * DISP_W; i++) S->snap[i] = src[i];
}

static void copyRow(uint16_t* dst, const uint16_t* src, int16_t x, int16_t w, bool lit) {
  for (int16_t i = x; i < x + w; i++) {
    uint16_t c = src[i];
    dst[i] = lit && c == FLAP ? FLAP_HI : c;
  }
}

// The new picture of rows [y, y+h) in [x, x+w) is on the canvas, the old one in SNAP. Progress p of
// 256: first the old top half falls over the split, showing the new top behind it; then the new
// bottom half comes down over the old bottom. The turning flap's tiles catch the light.
static void flip(int16_t x, int16_t w, int16_t y, int16_t h, uint16_t p) {
  if (p >= 256 || !S) return;
  const uint16_t* SNAP = S->snap;
  uint16_t* buf = canvas.getBuffer();
  const int16_t top = h / 2, bottom = h - top, mid = y + top;
  if (p < 128) {
    int16_t fh = (int32_t)top * (128 - p) / 128;
    for (int16_t r = mid - fh; r < mid; r++) {
      int16_t src = (int32_t)(r - (mid - fh)) * top / fh;
      copyRow(buf + r * DISP_W, SNAP + src * DISP_W, x, w, true);
    }
    for (int16_t r = mid; r < y + h; r++) copyRow(buf + r * DISP_W, SNAP + (r - y) * DISP_W, x, w, false);
    if (fh > 0 && mid - fh - 1 >= y) canvas.drawFastHLine(x, mid - fh - 1, w, SPLIT);
  } else {
    int16_t fh = (int32_t)bottom * (p - 128) / 128;
    // Reads rows at or below the one it writes, so going down never reads a row it has changed
    for (int16_t r = mid; r < mid + fh; r++) {
      int16_t src = mid + (int32_t)(r - mid) * bottom / fh;
      copyRow(buf + r * DISP_W, buf + src * DISP_W, x, w, true);
    }
    for (int16_t r = mid + fh; r < y + h; r++) copyRow(buf + r * DISP_W, SNAP + (r - y) * DISP_W, x, w, false);
    if (mid + fh < y + h) canvas.drawFastHLine(x, mid + fh, w, SPLIT);
  }
}

// ── States ──────────────────────────────────────────────────────

static Mood shown(const Session& s) { return s.mood < MOOD_UNKNOWN ? s.mood : MOOD_IDLE; }

static const char* const WORDS[7] = {"候机", "值机中", "登机中", "请到柜台", "已起飞", "延误", "过夜"};

// A status cell's colours. lit: the alerting blink's on phase.
struct Look { uint16_t fill, ink, outline; };

static Look lookOf(Mood m, bool alert, bool lit) {
  switch (m) {
    case MOOD_THINKING: return {FLAP, WHITE, 0};
    case MOOD_WORKING:  return {GREEN, INK, 0};
    case MOOD_WAITING:  return alert && lit ? Look{INK, AMBER, AMBER} : Look{AMBER, INK, 0};
    case MOOD_DONE:     return {FLAP, CYAN, CYAN};
    case MOOD_ERROR:    return alert && !lit ? Look{FLAP, RED_LT, RED} : Look{RED, WHITE, 0};
    case MOOD_SLEEPING: return {ROWBG, GREY, 0};
    default:            return {FLAP, AMBER, 0};
  }
}

enum Face : uint8_t { FACE_BLANK, FACE_BLUR, FACE_WORD };

// A status cell at unit u (1 in a row, 2 in the close-up). word: the mask slot of the 2x word.
static void cell(Mood m, bool alert, Face face, int16_t x, int16_t y, int16_t w, int16_t h, uint8_t u,
                 uint8_t word, unsigned long now) {
  bool lit = blink(now, 600);
  Look k = lookOf(m, alert, lit);
  if (face != FACE_WORD) {   // a blank flap, or one that passes a word too fast to read
    tile(x, y, w, h, FLAP);
    if (face == FACE_BLUR) {
      for (uint8_t i = 0; i < 4; i++) {
        canvas.fillRect(x + (6 + i * 12) * w / CHIP_W, y + h / 2 - 5 * u + (i % 3) * 3 * u, 8 * u, u + 1, k.ink == INK ? k.fill : k.ink);
      }
    }
    return;
  }
  canvas.fillRect(x, y, w, h, k.fill);
  if (k.outline) canvas.drawRect(x, y, w, h, k.outline);

  // Icon, word and a trailing mark, centred together
  const char* const* icon = nullptr;
  int16_t dx = 0, dy = 0;
  switch (m) {
    case MOOD_WORKING: icon = ARROW; dx = (now / 200) % 3 * u; break;     // marches to the gate
    case MOOD_WAITING: icon = ASK; dy = -(int16_t)((now / 300) % 2) * u; break;
    case MOOD_DONE:    icon = PLANE_UP; dx = ((int16_t)((now / 300) % 4) - 2) * u; break;   // taxies off
    case MOOD_ERROR:   icon = BANG; break;
    default: break;
  }
  int16_t iw = icon ? (spriteW(icon) + 2) * u : 0;
  int16_t tw = u == 1 ? widthOf(WORDS[m]) : 2 * maskW[word];
  int16_t tail = m == MOOD_THINKING ? 13 * u : m == MOOD_SLEEPING ? 12 * u : 0;
  int16_t gx = x + (w - iw - tw - tail) / 2;
  // The split shows either side of the word; through it, it would read as a strikethrough
  uint16_t gap = k.fill == FLAP || k.fill == ROWBG ? BASE : SPLIT;
  int16_t gl = gx - 3 * u, gr = gx + iw + tw + tail + 2 * u;
  if (gl > x + 1) canvas.drawFastHLine(x + 1, y + h / 2, gl - x - 1, gap);
  if (gr < x + w - 1) canvas.drawFastHLine(gr, y + h / 2, x + w - 1 - gr, gap);
  int16_t textTop = y + (h - 12 * u) / 2;   // a 12 px line, ascent 10 over the baseline
  if (icon && !(m == MOOD_ERROR && alert && !lit)) {
    int16_t iy = y + (h - 7 * u) / 2;
    sprite(icon, 7, gx + dx - (m == MOOD_WORKING ? u : 0), iy + dy, u, k.ink);
  }
  if (u == 1) text(WORDS[m], gx + iw, textTop + 10, k.ink);
  else big(word, gx + iw, textTop - u, k.ink);
  int16_t tx = gx + iw + tw + 3 * u, base = textTop + 10 * u;
  if (m == MOOD_THINKING) {   // three dots, lit one by one
    uint8_t lit3 = (now / 300) % 4;
    for (uint8_t i = 0; i < 3; i++) canvas.fillRect(tx + i * 4 * u, base - 3 * u, 2 * u, 2 * u, i < lit3 ? WHITE : BASE);
  } else if (m == MOOD_SLEEPING) {   // two z's drifting up
    uint8_t p = (now / 400) % 3;
    sprite(ZED, 5, tx, base - 5 * u - p * u, u, GREY);
    if (p) sprite(ZED, 5, tx + 5 * u, base - 8 * u - (p - 1) * u, u, GREY);
  }
}

// A status cell that turns over when the state changes: blank, a blur, then the word
static void turningCell(const Session& s, int16_t x, int16_t y, int16_t w, int16_t h, uint8_t u, uint8_t word,
                        bool flips, unsigned long now) {
  Mood m = shown(s);
  bool alert = isAlerting(s);
  unsigned long t = now - s.moodSinceMs;
  if (!flips || t >= 2 * FLIP_MS) {
    cell(m, alert, FACE_WORD, x, y, w, h, u, word, now);
    return;
  }
  uint8_t stage = t / FLIP_MS;
  cell(m, alert, stage ? FACE_BLUR : FACE_BLANK, x, y, w, h, u, word, now);
  snap(y, h);
  cell(m, alert, stage ? FACE_WORD : FACE_BLUR, x, y, w, h, u, word, now);
  flip(x, w, y, h, (t % FLIP_MS) * 256 / FLIP_MS);
}

// ── Flight numbers ──────────────────────────────────────────────

// The agent tag and three digits that stay with the session
static void flightNo(const Session& s, char out[6]) {
  uint32_t h = 2166136261u;   // FNV-1a, then mixed so ids that differ in one letter land far apart
  for (const char* p = s.id; *p; p++) h = (h ^ (uint8_t)*p) * 16777619u;
  h ^= h >> 15;
  h *= 0x2C1B3C6Du;
  h ^= h >> 12;
  out[0] = s.src[0] ? s.src[0] : '-';
  out[1] = s.src[0] && s.src[1] ? s.src[1] : '-';
  snprintf(out + 2, 4, "%03u", (unsigned)(100 + h % 900));
}

// Five flap tiles at unit u, a gap after the tag. code null: blank tiles.
static void codeTiles(const char* code, int16_t x, int16_t y, uint8_t u, uint16_t face, uint16_t ink) {
  const int16_t tw = u == 1 ? 8 : 14, th = u == 1 ? 16 : 22, pitch = tw + u + (u == 1 ? 0 : 1);
  for (uint8_t i = 0; i < 5; i++) {
    int16_t tx = x + i * pitch + (i >= 2 ? 2 * u + (u == 1 ? 0 : 2) : 0);
    tile(tx, y, tw, th, face);
    if (!code) continue;
    char c[2] = {code[i], 0};
    if (u == 1) text(c, tx + (tw - widthOf(c)) / 2, y + 13, ink);
    else small(c, tx + 2, y + 4, ink, 2);
  }
}

static int16_t codeWidth(uint8_t u) { return u == 1 ? 5 * 9 + 2 : 5 * 16 + 6; }

// ── The board ───────────────────────────────────────────────────

static uint8_t onPage(uint8_t p) {
  uint8_t first = p * T->perPage;
  return sessionCount > first ? min<uint8_t>(sessionCount - first, T->perPage) : 0;
}

// Plane and 出发; the flight count and, with more than one page, a square a page. Another page's
// square blinks in the colour of an alerting session on it.
static void header(uint8_t active, bool count, unsigned long now) {
  canvas.fillRect(0, 0, DISP_W, HEAD_H, BASE);
  sprite(PLANE_TOP, 10, 6, 5, 1, AMBER);
  text("出发", 22, 16, AMBER);
  int16_t x = DISP_W - 6;
  uint8_t pages = pageCount();
  if (pages > 1) {
    for (int8_t p = pages - 1; p >= 0; p--) {
      x -= 7;
      uint16_t c = p == active ? AMBER : FLAP_HI;
      for (uint8_t i = p * T->perPage; i < sessionCount && i < (p + 1) * T->perPage; i++) {
        if (p != active && isAlerting(sessions[i]) && blink(now, 600)) c = stateColor(sessions[i].mood);
      }
      canvas.fillRect(x, 8, 6, 6, c);
      x -= 3;
    }
    x -= 4;
  }
  if (count) {
    char n[16];
    snprintf(n, sizeof(n), "%u个航班", sessionCount);
    text(n, x - widthOf(n), 16, AMBER_DK);
  }
  canvas.drawFastHLine(0, HEAD_H - 1, DISP_W, FLAP);
}

static void columnHeads() {
  canvas.fillRect(0, HEAD_H, DISP_W, ROWS_Y - HEAD_H, BASE);
  text("航司", 3, 33, AMBER_DK);
  text("航班", CODE_X, 33, AMBER_DK);
  text("目的地", DEST_X, 33, AMBER_DK);
  text("状态", CHIP_X + 2, 33, AMBER_DK);
}

static void blankRow(int16_t y0) {
  canvas.fillRect(0, y0, DISP_W, ROW_H, BASE);
  canvas.fillRect(1, y0 + 1, DISP_W - 2, ROW_H - 2, ROWBG);
  codeTiles(nullptr, CODE_X, y0 + 9, 1, FLAP, 0);
  tile(CHIP_X, y0 + 6, CHIP_W, 22, FLAP);
}

// One flight in rows [y0, y0+ROW_H)
static void drawRow(const Session* sp, int16_t y0, bool flips, unsigned long now) {
  if (!sp) { blankRow(y0); return; }
  const Session& s = *sp;
  Mood m = shown(s);
  bool alert = isAlerting(s);
  bool lit = blink(now, 600);
  bool flash = m == MOOD_WAITING && alert && lit;   // the whole row lights up amber
  uint16_t panel = ROWBG, outline = 0, face = FLAP, code = AMBER, dest = WHITE;
  switch (m) {
    case MOOD_WAITING:
      panel = flash ? AMBER : WAIT_BG;
      outline = AMBER;
      if (flash) { face = INK; dest = INK; }
      break;
    case MOOD_ERROR: panel = ERR_BG; outline = RED; break;
    case MOOD_SLEEPING: code = GREY; dest = GREY; break;
    default: break;
  }
  canvas.fillRect(0, y0, DISP_W, ROW_H, BASE);
  canvas.fillRect(1, y0 + 1, DISP_W - 2, ROW_H - 2, panel);
  if (flash) canvas.fillRect(1, y0 + 1, CODE_X - 3, ROW_H - 2, WAIT_BG);   // the agents stay on dark
  if (outline) canvas.drawRect(1, y0 + 1, DISP_W - 2, ROW_H - 2, outline);
  if (m == MOOD_ERROR && alert && lit) canvas.fillRect(1, y0 + 1, 3, ROW_H - 2, RED);

  drawCreature(s.src, s.color, m, s.moodSinceMs, false, GATE_X, y0 + 29, 2, now);
  if (s.followerCount) {   // the first subagent beside it, +N for the rest
    const Follower& f = s.followers[0];
    unsigned long age = now - f.bornMs;
    int16_t drop = age < 400 ? (400 - age) / 100 : 0;
    drawCreature(s.src, s.color, f.mood, f.moodSinceMs, f.mood == MOOD_WAITING, FOLLOW_X, y0 + 29 - drop, 1, now + 110);
    if (s.followerCount > 1) {
      char more[5];
      snprintf(more, sizeof(more), "+%u", s.followerCount - 1);
      small(more, FOLLOW_X, y0 + 4, AMBER);
    }
  }
  char no[6];
  flightNo(s, no);
  codeTiles(no, CODE_X, y0 + 9, 1, face, code);
  drawLabel(labelOf(s), DEST_X, y0 + 22, DEST_R - DEST_X, dest);
  turningCell(s, CHIP_X, y0 + 6, CHIP_W, 22, 1, 0, flips, now);
}

// ── One session: the gate display ───────────────────────────────

static void gate(const Session& s, unsigned long now) {
  Mood m = shown(s);
  bool alert = isAlerting(s);
  // The agent at the gate, its subagents queuing beside it, the group centred
  const int16_t feet = 108, u = 6, pitch = 28;
  uint8_t n = s.followerCount, queued = n <= 3 ? n : 2;
  int16_t groupW = 12 * u + (n ? 8 + queued * pitch + (queued < n ? 24 : 0) : 0);
  int16_t gx = (DISP_W - groupW) / 2;
  canvas.fillRect(8, feet + 1, DISP_W - 16, 2, FLAP);
  drawCreature(s.src, s.color, m, s.moodSinceMs, false, gx, feet, u, now);
  for (uint8_t i = 0; i < queued; i++) {
    const Follower& f = s.followers[i];
    unsigned long age = now - f.bornMs;
    int16_t drop = age < 400 ? (400 - age) / 40 : 0;
    drawCreature(s.src, s.color, f.mood, f.moodSinceMs, f.mood == MOOD_WAITING, gx + 12 * u + 8 + i * pitch,
                 feet - drop, 2, now + i * 110);
  }
  if (queued < n) {
    char more[5];
    snprintf(more, sizeof(more), "+%u", n - queued);
    small(more, gx + 12 * u + 8 + queued * pitch + 1, feet - 16, AMBER, 2);
  }

  char no[6];
  flightNo(s, no);
  codeTiles(no, (DISP_W - codeWidth(2)) / 2, 116, 2, FLAP, m == MOOD_SLEEPING ? GREY : AMBER);
  big(1, (DISP_W - 2 * maskW[1]) / 2, 144, m == MOOD_SLEEPING ? GREY : WHITE);

  int16_t iw = m == MOOD_WORKING || m == MOOD_WAITING ? 7 : m == MOOD_DONE ? 11 : m == MOOD_ERROR ? 4 : 0;
  int16_t tail = m == MOOD_THINKING || m == MOOD_SLEEPING ? 13 : 0;
  int16_t w = 2 * (iw + maskW[2] + tail) + 24;
  turningCell(s, (DISP_W - w) / 2, 176, w, 32, 2, 2, true, now);

  if (s.title[0]) {   // the directory, under the board
    char dir[sizeof(s.name)];
    int16_t dw = fitLabel(dir, sizeof(dir), s.name, DISP_W - 24);
    text(dir, (DISP_W - dw) / 2, 230, AMBER_DK);
  }
  // Needs you, or failed: the screen's edge blinks
  if (alert && blink(now, 600) && (m == MOOD_WAITING || m == MOOD_ERROR)) {
    uint16_t c = m == MOOD_WAITING ? AMBER : RED;
    canvas.drawRect(0, 0, DISP_W, DISP_H, c);
    canvas.drawRect(1, 1, DISP_W - 2, DISP_H - 2, c);
  }
}

// ── Hooks ───────────────────────────────────────────────────────

static void page(uint8_t first, uint8_t count, int16_t, int16_t, unsigned long now) {
  scratch();
  bool solo = sessionCount == 1 && count == 1;
  if (solo) {   // the big words, before anything else is drawn over the rows they borrow
    prepare(1, labelOf(sessions[first]), 108);   // nine characters, 216 px doubled
    prepare(2, WORDS[shown(sessions[first])]);
  }
  canvas.fillRect(0, 0, DISP_W, DISP_H, BASE);
  header(first / T->perPage, true, now);
  if (solo) {
    gate(sessions[first], now);
    return;
  }
  columnHeads();
  for (uint8_t k = 0; k < ROWS; k++) drawRow(k < count ? &sessions[first + k] : nullptr, ROWS_Y + k * ROW_H, true, now);
}

// Every row turns over to the next page's flight, the top row first
static void transition(uint8_t from, uint8_t to, uint16_t progress, int16_t, unsigned long now) {
  scratch();
  canvas.fillRect(0, 0, DISP_W, DISP_H, BASE);
  header(to, true, now);
  columnHeads();
  uint8_t a = onPage(from), b = onPage(to);
  const int16_t span = 171, stagger = (TRANSITION_ONE - span) / (ROWS - 1);
  for (uint8_t k = 0; k < ROWS; k++) {
    int16_t y0 = ROWS_Y + k * ROW_H;
    const Session* olds = k < a ? &sessions[from * T->perPage + k] : nullptr;
    const Session* news = k < b ? &sessions[to * T->perPage + k] : nullptr;
    int32_t p = ((int32_t)progress - k * stagger) * 256 / span;
    if (p <= 0) { drawRow(olds, y0, false, now); continue; }
    drawRow(news, y0, false, now);
    if (p >= 256) continue;
    drawRow(olds, y0, false, now);
    snap(y0, ROW_H);
    drawRow(news, y0, false, now);
    flip(0, DISP_W, y0, ROW_H, p);
  }
}

static int16_t noPager(uint8_t) { return 0; }

// Nobody connected: 暂无航班 on big flaps, the blank rows above and below turning over one after
// another, and a plane parked on the apron in the last row, its beacon blinking
static void idleScreen(unsigned long now) {
  scratch();
  prepare(0, "暂无航班");
  canvas.fillRect(0, 0, DISP_W, DISP_H, BASE);
  header(0, false, now);
  columnHeads();
  static const uint8_t BLANK[3] = {0, 1, 4};
  uint8_t turning = (now / 500) % 3;
  for (uint8_t i = 0; i < 3; i++) {
    int16_t y0 = ROWS_Y + BLANK[i] * ROW_H;
    blankRow(y0);
    if (i != turning) continue;
    snap(y0, ROW_H);
    flip(0, DISP_W, y0, ROW_H, (now % 500) * 256 / 500);
  }
  int16_t y0 = ROWS_Y + 2 * ROW_H;
  canvas.fillRect(1, y0 + 1, DISP_W - 2, 2 * ROW_H - 2, ROWBG);
  // One flap per character, each 2x
  const int16_t tw = 28, th = 30, pitch = 31, x0 = (DISP_W - 4 * pitch + 3) / 2, ty = y0 + 6;
  for (uint8_t i = 0; i < 4; i++) {
    tile(x0 + i * pitch, ty, tw, th, FLAP);
    big(0, x0 + i * pitch + 2, ty + 2, AMBER, 12 * i, 12 * i + 12);
  }
  const char* sub = "等待会话接入";
  int16_t sw = widthOf(sub);
  text(sub, (DISP_W - sw) / 2 - 6, y0 + 58, AMBER_DK);
  uint8_t dots = (now / 300) % 4;
  for (uint8_t d = 0; d < dots; d++) canvas.fillRect((DISP_W + sw) / 2 - 4 + d * 4, y0 + 56, 2, 2, AMBER_DK);
  // The apron: a taxi line and the plane at its stand
  int16_t ay = ROWS_Y + 5 * ROW_H;
  canvas.fillRect(1, ay + 1, DISP_W - 2, ROW_H - 2, ROWBG);
  for (int16_t x = 8; x < DISP_W - 8; x += 12) canvas.fillRect(x, ay + 29, 6, 1, AMBER_DK);
  const int16_t px = (DISP_W - 2 * spriteW(PARKED)) / 2, py = ay + 12;
  sprite(PARKED, 8, px, py, 2, GREY);
  for (int16_t wx = px + 10; wx < px + 36; wx += 4) canvas.fillRect(wx, py + 6, 2, 2, ROWBG);   // windows
  canvas.fillRect(px + 2, py + 6, 3, 2, ROWBG);                                                 // cockpit
  if (blink(now, 1000)) canvas.fillRect(px + 22, py + 1, 3, 3, RED);                            // beacon
}

// The settings confirmation: a flap panel, one line per changed setting
static void notice(const char* msg, unsigned long) {
  char lines[3][48];
  uint8_t n = 0;
  int16_t widest = 0;
  for (const char* p = msg; *p && n < 3;) {
    const char* sep = strstr(p, "  ");
    int len = sep ? (int)(sep - p) : (int)strlen(p);
    snprintf(lines[n], sizeof(lines[n]), "%.*s", len, p);
    widest = max<int16_t>(widest, widthOf(lines[n]));
    n++;
    if (!sep) break;
    p = sep + 2;
  }
  const int16_t head = 18, lineH = 18;
  int16_t w = min<int16_t>(max<int16_t>(widest + 28, 132), DISP_W - 16), h = head + n * lineH + 8;
  int16_t x = (DISP_W - w) / 2, y = (DISP_H - h) / 2;
  canvas.fillRect(x + 3, y + 3, w, h, SPLIT);
  canvas.fillRect(x, y, w, h, FLAP);
  canvas.drawRect(x, y, w, h, AMBER);
  canvas.fillRect(x, y, w, head, AMBER);
  sprite(PLANE_TOP, 10, x + 6, y + 4, 1, INK);
  text("设置", x + 22, y + 14, INK);
  for (uint8_t i = 0; i < n; i++) {
    int16_t lw = widthOf(lines[i]);
    text(lines[i], x + (w - lw) / 2, y + head + (i + 1) * lineH - 4, WHITE);
  }
}

const Theme THEME_DEPARTURES = {
  101, "departures", "航班屏", "机场出发大屏，每个会话是一班航班", 0xF5A623, 3, ROWS,
  // A page cycle of 6895 + 305 = 7200 ms on the host, the squad scene's period
  6895,
  {
    BASE, SPLIT, AMBER, RED,               // bg gap waitFlash errorFrame
    FLAP, FLAP, WHITE, AMBER, AMBER,       // plate tileBorder text tag more
    BASE, AMBER, FLAP_HI,                  // pagerBg pagerOn pagerOff
    GREY, BASE,                            // smoke sleepTarget: sleepers fade into the board
    FLAP, WHITE,                           // toastBg toastText
    {AMBER_DK, WHITE, GREEN, AMBER, CYAN, RED, GREY},
    {ORANGE, CYAN, VIOLET, TEAL, SLATE, AMBER},
    {AMBER, CYAN, GREEN, WHITE, VIOLET, ORANGE},
  },
  SKINS, KNOT_LOGO,
  {I_GEAR_A, I_GEAR_B, I_KEYS_A, I_KEYS_B, I_ASK, I_CHECK, I_CROSS, I_ZZZ},
  {nullptr, nullptr, idleScreen, nullptr, page, transition, noPager, nullptr, notice, nullptr},
  // Squad: the scene's 7200 ms (one page, no page change). The gate display: the scene's 6000 holds
  // the 500 ms waiting hop and every period here; the empty board: 6000 holds its 1500 ms cascade
  // and 1000 ms beacon.
  {{0, 0, 0}, {0, 0, 0}, {0, 0, 0}},
};

